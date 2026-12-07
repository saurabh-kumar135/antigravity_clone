#!/usr/bin/env python3
"""
Multi-Account Google Drive MCP Server
Enables AI agents to search, inspect, read, and download files from multiple Google Drive accounts.
Supports stdio JSON-RPC protocol for MCP integration as well as CLI operations.
"""

import os
import sys
import json
import logging
import io
from pathlib import Path
from typing import Dict, Any, List, Optional

import requests
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload
from dotenv import load_dotenv

# Base configuration paths
WORKSPACE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_DIR = os.path.expanduser("~/.config/gdrive_mcp")
ACCOUNTS_DIR = os.path.join(CONFIG_DIR, "accounts")
OAUTH_SECRETS_PATH = os.path.join(WORKSPACE_DIR, "oauth.json")

load_dotenv(os.path.join(WORKSPACE_DIR, ".env"))

# Scopes required for Google Drive & Profile info
SCOPES = [
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "openid"
]

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", stream=sys.stderr)
logger = logging.getLogger("GDriveMCPServer")


class MultiAccountGDriveManager:
    """Manages credentials, Drive API clients, and operations across multiple Google accounts."""

    def __init__(self):
        os.makedirs(ACCOUNTS_DIR, exist_ok=True)
        self.clients: Dict[str, Any] = {}
        self.account_info: Dict[str, Dict[str, Any]] = {}
        self._load_all_accounts()

    def _get_client_config(self) -> Dict[str, Any]:
        """Loads OAuth client secrets from oauth.json or fallback env variables."""
        if os.path.exists(OAUTH_SECRETS_PATH):
            try:
                with open(OAUTH_SECRETS_PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return data
            except Exception as e:
                logger.warning(f"Error reading {OAUTH_SECRETS_PATH}: {e}")

        # Fallback from .env
        client_id = os.getenv("GMAIL_CLIENT_ID")
        client_secret = os.getenv("GMAIL_CLIENT_SECRET")
        if client_id and client_secret:
            return {
                "installed": {
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                    "redirect_uris": ["http://localhost"]
                }
            }
        raise ValueError("No Google OAuth credentials found in oauth.json or .env")

    def _load_all_accounts(self):
        """Loads and refreshes credentials for all authorized accounts."""
        self.clients.clear()
        self.account_info.clear()

        for filename in os.listdir(ACCOUNTS_DIR):
            if filename.endswith(".json"):
                account_path = os.path.join(ACCOUNTS_DIR, filename)
                try:
                    with open(account_path, "r", encoding="utf-8") as f:
                        token_data = json.load(f)

                    creds = Credentials.from_authorized_user_info(token_data, SCOPES)
                    if creds and creds.expired and creds.refresh_token:
                        creds.refresh(Request())
                        with open(account_path, "w", encoding="utf-8") as f:
                            f.write(creds.to_json())

                    if creds and creds.valid:
                        service = build("drive", "v3", credentials=creds, cache_discovery=False)
                        email = token_data.get("email", filename.replace(".json", ""))
                        self.clients[email] = service
                        self.account_info[email] = {
                            "email": email,
                            "name": token_data.get("name", "Google Account"),
                            "status": "connected"
                        }
                except Exception as e:
                    logger.error(f"Failed to load credentials from {filename}: {e}")

    def get_auth_url(self) -> Dict[str, Any]:
        """Generates an OAuth authorization URL for the user to link a Google account."""
        client_config = self._get_client_config()
        cfg = client_config.get("web") or client_config.get("installed")
        client_id = cfg["client_id"]
        redirect_uri = "https://developers.google.com/oauthplayground"

        scopes_encoded = "+".join([
            "https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fdrive.readonly",
            "https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fuserinfo.email",
            "https%3A%2F%2Fwww.googleapis.com%2Fauth%2Fuserinfo.profile",
            "openid"
        ])

        auth_url = (
            f"https://accounts.google.com/o/oauth2/auth?"
            f"response_type=code&"
            f"client_id={client_id}&"
            f"redirect_uri={redirect_uri}&"
            f"scope={scopes_encoded}&"
            f"access_type=offline&"
            f"prompt=consent"
        )
        return {
            "success": True,
            "auth_url": auth_url,
            "instructions": (
                "1. Open the auth_url in your browser.\n"
                "2. Sign in with the Google Account you wish to add.\n"
                "3. Grant permissions for Google Drive.\n"
                "4. Copy the authorization code from the input box or URL (e.g. 4/0A...) and submit it."
            )
        }

    def save_auth_code(self, auth_code: str) -> Dict[str, Any]:
        """Exchanges an authorization code from OAuth Playground / Redirect for tokens and saves it."""
        try:
            client_config = self._get_client_config()
            cfg = client_config.get("web") or client_config.get("installed")
            client_id = cfg["client_id"]
            client_secret = cfg["client_secret"]

            # Exchange code for token
            token_resp = requests.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "code": auth_code.strip(),
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": "https://developers.google.com/oauthplayground",
                    "grant_type": "authorization_code"
                }
            )
            if token_resp.status_code != 200:
                return {"success": False, "error": f"Token exchange failed: {token_resp.text}"}

            token_data = token_resp.json()
            access_token = token_data.get("access_token")

            # Fetch account profile email
            user_info_resp = requests.get(
                "https://www.googleapis.com/oauth2/v2/userinfo",
                headers={"Authorization": f"Bearer {access_token}"}
            )
            email = "account"
            name = "Google Account"
            if user_info_resp.status_code == 200:
                uinfo = user_info_resp.json()
                email = uinfo.get("email", email)
                name = uinfo.get("name", name)

            token_data["email"] = email
            token_data["name"] = name
            token_data["client_id"] = client_id
            token_data["client_secret"] = client_secret

            # Save token file
            save_path = os.path.join(ACCOUNTS_DIR, f"{email}.json")
            with open(save_path, "w", encoding="utf-8") as f:
                json.dump(token_data, f, indent=2)

            # Reload accounts
            self._load_all_accounts()

            return {
                "success": True,
                "message": f"Successfully authorized Google Drive account: {email} ({name})",
                "email": email,
                "name": name
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    def list_accounts(self) -> Dict[str, Any]:
        """Returns all connected Google Drive accounts and storage quota."""
        self._load_all_accounts()
        accounts = []
        for email, service in self.clients.items():
            quota = {}
            try:
                about = service.about().get(fields="user, storageQuota").execute()
                storage = about.get("storageQuota", {})
                quota = {
                    "limit_bytes": storage.get("limit"),
                    "usage_bytes": storage.get("usage"),
                    "usage_in_drive_bytes": storage.get("usageInDrive")
                }
            except Exception:
                pass

            accounts.append({
                "email": email,
                "name": self.account_info.get(email, {}).get("name", ""),
                "status": "connected",
                "quota": quota
            })

        return {"success": True, "accounts": accounts, "total_accounts": len(accounts)}

    def search_files(self, query: str, account: Optional[str] = None, max_results: int = 25) -> Dict[str, Any]:
        """Searches files across all accounts or a specified account by filename or text query."""
        self._load_all_accounts()
        target_accounts = [account] if account and account in self.clients else list(self.clients.keys())

        if not target_accounts:
            return {"success": False, "error": "No authorized Google Drive accounts found. Please add an account first."}

        # Build Drive API query
        clean_q = query.replace("'", "\\'")
        if "=" in query or "contains" in query:
            q_filter = f"trashed = false and ({query})"
        else:
            q_filter = f"trashed = false and (name contains '{clean_q}' or fullText contains '{clean_q}')"

        all_matches = []
        for acc_email in target_accounts:
            service = self.clients[acc_email]
            try:
                results = service.files().list(
                    q=q_filter,
                    pageSize=max_results,
                    fields="files(id, name, mimeType, size, modifiedTime, webViewLink, webContentLink, parents)"
                ).execute()

                files = results.get("files", [])
                for f in files:
                    f["account"] = acc_email
                    all_matches.append(f)
            except Exception as e:
                logger.error(f"Error searching Drive account {acc_email}: {e}")

        return {
            "success": True,
            "query": query,
            "total_found": len(all_matches),
            "files": all_matches
        }

    def list_files(self, folder_id: str = "root", account: Optional[str] = None, max_results: int = 30) -> Dict[str, Any]:
        """Lists files and subfolders in a specific folder for an account."""
        self._load_all_accounts()
        target_accounts = [account] if account and account in self.clients else list(self.clients.keys())
        if not target_accounts:
            return {"success": False, "error": "No authorized Google Drive accounts found."}

        acc_email = target_accounts[0]
        service = self.clients[acc_email]
        try:
            q_filter = f"'{folder_id}' in parents and trashed = false"
            results = service.files().list(
                q=q_filter,
                pageSize=max_results,
                fields="files(id, name, mimeType, size, modifiedTime, webViewLink)"
            ).execute()
            files = results.get("files", [])
            return {"success": True, "account": acc_email, "folder_id": folder_id, "files": files}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def download_file(self, file_id: str, destination_path: str, account: Optional[str] = None) -> Dict[str, Any]:
        """Downloads a binary file or exports a Google Doc/Sheet to the local filesystem."""
        self._load_all_accounts()
        target_accounts = [account] if account and account in self.clients else list(self.clients.keys())
        if not target_accounts:
            return {"success": False, "error": "No authorized Google Drive accounts found."}

        # Try to find which account holds this file
        found_service = None
        found_meta = None
        for acc in target_accounts:
            service = self.clients[acc]
            try:
                meta = service.files().get(file_id=file_id, fields="id, name, mimeType, size").execute()
                if meta:
                    found_service = service
                    found_meta = meta
                    break
            except Exception:
                continue

        if not found_service or not found_meta:
            return {"success": False, "error": f"File with ID '{file_id}' not found in any authorized account."}

        try:
            mime = found_meta.get("mimeType", "")
            dest_full = os.path.abspath(destination_path)
            os.makedirs(os.path.dirname(dest_full), exist_ok=True)

            # Export Google Docs / Sheets
            if mime == "application/vnd.google-apps.document":
                request = found_service.files().export_media(fileId=file_id, mimeType="application/pdf")
            elif mime == "application/vnd.google-apps.spreadsheet":
                request = found_service.files().export_media(fileId=file_id, mimeType="application/pdf")
            else:
                request = found_service.files().get_media(fileId=file_id)

            fh = io.FileIO(dest_full, "wb")
            downloader = MediaIoBaseDownload(fh, request)
            done = False
            while not done:
                status, done = downloader.next_chunk()

            fh.close()
            return {
                "success": True,
                "message": f"Successfully downloaded '{found_meta.get('name')}' to {dest_full}",
                "destination": dest_full,
                "file_name": found_meta.get("name"),
                "size_bytes": os.path.getsize(dest_full)
            }
        except Exception as e:
            return {"success": False, "error": f"Download failed: {str(e)}"}


class GoogleDriveMCPServer:
    """MCP Protocol Server handler for Google Drive operations."""

    def __init__(self):
        self.manager = MultiAccountGDriveManager()

    def handle_request(self, request: Dict[str, Any]) -> Dict[str, Any]:
        method = request.get("method")
        params = request.get("params", {})

        if method == "list_accounts":
            return self.manager.list_accounts()
        elif method == "get_auth_url":
            return self.manager.get_auth_url()
        elif method == "save_auth_code":
            return self.manager.save_auth_code(params.get("code", ""))
        elif method == "search_files":
            return self.manager.search_files(
                query=params.get("query", ""),
                account=params.get("account"),
                max_results=int(params.get("max_results", 25))
            )
        elif method == "list_files":
            return self.manager.list_files(
                folder_id=params.get("folder_id", "root"),
                account=params.get("account"),
                max_results=int(params.get("max_results", 30))
            )
        elif method == "download_file":
            return self.manager.download_file(
                file_id=params.get("file_id", ""),
                destination_path=params.get("destination_path", ""),
                account=params.get("account")
            )
        else:
            return {"success": False, "error": f"Unknown method: {method}"}


def main():
    server = GoogleDriveMCPServer()
    print("Multi-Account Google Drive MCP Server initialized.", file=sys.stderr)

    # CLI mode check
    if len(sys.argv) > 1:
        cmd = sys.argv[1]
        if cmd == "auth":
            res = server.manager.get_auth_url()
            print("\n🔗 Open this URL in your browser to authorize your Google Drive account:\n")
            print(res["auth_url"])
            print("\nThen run:")
            print(f"python3 {__file__} save-code <AUTHORIZATION_CODE>\n")
            sys.exit(0)
        elif cmd == "save-code" and len(sys.argv) > 2:
            code = sys.argv[2]
            res = server.manager.save_auth_code(code)
            print(json.dumps(res, indent=2))
            sys.exit(0)
        elif cmd == "list":
            res = server.manager.list_accounts()
            print(json.dumps(res, indent=2))
            sys.exit(0)
        elif cmd == "search" and len(sys.argv) > 2:
            query = " ".join(sys.argv[2:])
            res = server.manager.search_files(query)
            print(json.dumps(res, indent=2))
            sys.exit(0)

    # Standard JSON-RPC stdio loop
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            resp = server.handle_request(req)
            print(json.dumps(resp))
            sys.stdout.flush()
        except json.JSONDecodeError:
            print(json.dumps({"success": False, "error": "Invalid JSON input"}))
            sys.stdout.flush()


if __name__ == "__main__":
    main()
