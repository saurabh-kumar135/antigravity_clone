#!/usr/bin/env python3
"""
Slack Model Context Protocol (MCP) Server
------------------------------------------
A standards-compliant Model Context Protocol (MCP) server that exposes comprehensive
Slack workspace capabilities (Messaging, Channels, Threads, Reactions, Users, Files)
to any MCP-enabled AI client (Antigravity IDE, Claude Desktop, Cursor) over stdio JSON-RPC 2.0.

Authentication:
  Reads credentials from either:
  1. Environment variable: SLACK_BOT_TOKEN (starts with 'xoxb-') or SLACK_TOKEN
  2. Optional user token for search/advanced actions: SLACK_USER_TOKEN ('xoxp-')
  3. Local file: ~/.slack/credentials.json ({"bot_token": "xoxb-..."}) or ~/.slack/slack.json
  4. Local .env file in workspace or server directory
"""

import sys
import os
import json
import logging
import asyncio
from typing import Any, Dict, List, Optional
import httpx

# Configure logging to stderr so stdout remains strictly reserved for JSON-RPC 2.0 messages
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    stream=sys.stderr
)
logger = logging.getLogger("slack-mcp-server")

SLACK_API_BASE = "https://slack.com/api"

# -- Credential Resolution ---------------------------------------------------

def get_slack_bot_token() -> Optional[str]:
    """Resolve Slack Bot token from environment variables, config files, or .env."""
    token = os.getenv("SLACK_BOT_TOKEN") or os.getenv("SLACK_TOKEN")
    if token and token.strip():
        return token.strip()

    # Search local config locations
    potential_paths = [
        os.path.expanduser("~/.slack/credentials.json"),
        os.path.expanduser("~/.slack/slack.json"),
        os.path.expanduser("~/.config/slack/credentials.json"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"),
        "/home/saurabh-kumar123/Desktop/Desktop/express/.env",
        os.path.expanduser("~/.env")
    ]
    for path in potential_paths:
        if os.path.exists(path):
            try:
                if path.endswith(".json"):
                    with open(path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        tok = data.get("bot_token") or data.get("token") or data.get("slack_token")
                        if tok and str(tok).strip():
                            return str(tok).strip()
                elif path.endswith(".env") or ".env" in path:
                    with open(path, "r", encoding="utf-8") as f:
                        for line in f:
                            clean_line = line.strip()
                            if clean_line.startswith("SLACK_BOT_TOKEN="):
                                val = clean_line.split("SLACK_BOT_TOKEN=", 1)[1].strip().strip('"').strip("'")
                                if val:
                                    return val
                            elif clean_line.startswith("SLACK_TOKEN="):
                                val = clean_line.split("SLACK_TOKEN=", 1)[1].strip().strip('"').strip("'")
                                if val:
                                    return val
            except Exception as e:
                logger.warning("Failed to parse credential file %s: %s", path, e)

    return None

def get_slack_user_token() -> Optional[str]:
    """Resolve optional Slack User token for user-scoped actions (e.g. search)."""
    token = os.getenv("SLACK_USER_TOKEN")
    if token and token.strip():
        return token.strip()
    return None

def get_headers(use_user_token: bool = False) -> Dict[str, str]:
    """Build standard authorization headers for Slack API."""
    token = get_slack_user_token() if use_user_token else get_slack_bot_token()
    if not token and use_user_token:
        # Fall back to bot token if user token is not configured
        token = get_slack_bot_token()

    if not token:
        raise ValueError(
            "Slack Bot Token not configured. Please set the SLACK_BOT_TOKEN environment variable "
            "(e.g., 'xoxb-...') or save it in ~/.slack/credentials.json as {\"bot_token\": \"xoxb-...\"}. "
            "To get a token: 1. Go to https://api.slack.com/apps 2. Create an App 3. Add OAuth Scopes 4. Install to Workspace."
        )
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json"
    }

# -- Slack HTTP Client -------------------------------------------------------

async def slack_api_request(
    endpoint: str,
    method: str = "POST",
    params: Optional[Dict[str, Any]] = None,
    json_body: Optional[Dict[str, Any]] = None,
    use_user_token: bool = False
) -> Dict[str, Any]:
    """
    Execute an asynchronous HTTP request against Slack Web API.
    Handles rate-limits (HTTP 429) with exponential backoff and converts API errors.
    """
    try:
        headers = get_headers(use_user_token=use_user_token)
    except ValueError as auth_err:
        return {
            "error": "AUTHENTICATION_REQUIRED",
            "message": str(auth_err),
            "hint": "Set SLACK_BOT_TOKEN in your environment or ~/.slack/credentials.json"
        }

    url = f"{SLACK_API_BASE}/{endpoint.lstrip('/')}"
    max_retries = 3

    for attempt in range(max_retries):
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                if method.upper() == "GET":
                    response = await client.get(url, headers=headers, params=params)
                else:
                    response = await client.post(url, headers=headers, params=params, json=json_body)

                # Handle Rate Limiting
                if response.status_code == 429:
                    retry_after = int(response.headers.get("Retry-After", 1))
                    logger.warning("Slack rate limit encountered. Waiting %d seconds (attempt %d)...", retry_after, attempt + 1)
                    await asyncio.sleep(retry_after)
                    continue

                if response.status_code != 200:
                    return {
                        "error": f"HTTP_{response.status_code}",
                        "message": response.text
                    }

                data = response.json()
                if not data.get("ok", False):
                    err_msg = data.get("error", "unknown_error")
                    return {
                        "error": err_msg,
                        "needed": data.get("needed"),
                        "provided": data.get("provided"),
                        "detail": data
                    }
                return data

        except httpx.RequestError as exc:
            if attempt == max_retries - 1:
                return {"error": "NETWORK_ERROR", "message": str(exc)}
            await asyncio.sleep(1.0 * (attempt + 1))
        except Exception as exc:
            return {"error": "UNEXPECTED_ERROR", "message": str(exc)}

    return {"error": "RATE_LIMIT_EXCEEDED", "message": "Max retries reached due to rate limits"}

# -- Slack Tool Implementations ----------------------------------------------

async def tool_slack_check_auth(args: Dict[str, Any]) -> Dict[str, Any]:
    """Test authentication credentials and verify connectivity to workspace."""
    res = await slack_api_request("auth.test", method="POST")
    if "error" in res:
        return res
    return {
        "status": "authenticated",
        "team": res.get("team"),
        "team_id": res.get("team_id"),
        "user": res.get("user"),
        "user_id": res.get("user_id"),
        "bot_id": res.get("bot_id"),
        "url": res.get("url")
    }

async def tool_slack_list_channels(args: Dict[str, Any]) -> Dict[str, Any]:
    """List public or private channels in the workspace."""
    types = args.get("types", "public_channel,private_channel")
    exclude_archived = args.get("exclude_archived", True)
    limit = min(int(args.get("limit", 100)), 1000)
    cursor = args.get("cursor")

    params: Dict[str, Any] = {
        "types": types,
        "exclude_archived": str(exclude_archived).lower(),
        "limit": limit
    }
    if cursor:
        params["cursor"] = cursor

    res = await slack_api_request("conversations.list", method="GET", params=params)
    if "error" in res:
        return res

    channels = []
    for c in res.get("channels", []):
        channels.append({
            "id": c.get("id"),
            "name": c.get("name"),
            "is_private": c.get("is_private", False),
            "is_archived": c.get("is_archived", False),
            "is_member": c.get("is_member", False),
            "num_members": c.get("num_members", 0),
            "topic": c.get("topic", {}).get("value", ""),
            "purpose": c.get("purpose", {}).get("value", "")
        })

    return {
        "channels": channels,
        "next_cursor": res.get("response_metadata", {}).get("next_cursor")
    }

async def tool_slack_get_channel_info(args: Dict[str, Any]) -> Dict[str, Any]:
    """Retrieve detailed metadata about a Slack channel."""
    channel_id = args.get("channel_id")
    if not channel_id:
        return {"error": "channel_id is required"}

    params = {
        "channel": channel_id,
        "include_num_members": args.get("include_num_members", True)
    }
    res = await slack_api_request("conversations.info", method="GET", params=params)
    if "error" in res:
        return res
    return {"channel": res.get("channel")}

async def tool_slack_create_channel(args: Dict[str, Any]) -> Dict[str, Any]:
    """Create a new public or private Slack channel."""
    name = args.get("name")
    if not name:
        return {"error": "name is required"}
    is_private = bool(args.get("is_private", False))

    body = {
        "name": name.strip().lower().replace(" ", "-"),
        "is_private": is_private
    }
    res = await slack_api_request("conversations.create", method="POST", json_body=body)
    if "error" in res:
        return res
    return {
        "status": "channel_created",
        "channel": res.get("channel")
    }

async def tool_slack_join_channel(args: Dict[str, Any]) -> Dict[str, Any]:
    """Join an existing public channel."""
    channel_id = args.get("channel_id")
    if not channel_id:
        return {"error": "channel_id is required"}

    body = {"channel": channel_id}
    res = await slack_api_request("conversations.join", method="POST", json_body=body)
    if "error" in res:
        return res
    return {"status": "joined", "channel": res.get("channel")}

async def tool_slack_leave_channel(args: Dict[str, Any]) -> Dict[str, Any]:
    """Leave a channel."""
    channel_id = args.get("channel_id")
    if not channel_id:
        return {"error": "channel_id is required"}

    body = {"channel": channel_id}
    res = await slack_api_request("conversations.leave", method="POST", json_body=body)
    if "error" in res:
        return res
    return {"status": "left_channel", "channel_id": channel_id}

async def tool_slack_archive_channel(args: Dict[str, Any]) -> Dict[str, Any]:
    """Archive a channel."""
    channel_id = args.get("channel_id")
    if not channel_id:
        return {"error": "channel_id is required"}

    body = {"channel": channel_id}
    res = await slack_api_request("conversations.archive", method="POST", json_body=body)
    if "error" in res:
        return res
    return {"status": "archived", "channel_id": channel_id}

async def tool_slack_post_message(args: Dict[str, Any]) -> Dict[str, Any]:
    """Send a message or threaded reply to a Slack channel or DM."""
    channel_id = args.get("channel_id")
    text = args.get("text")
    if not channel_id:
        return {"error": "channel_id is required"}
    if not text and not args.get("blocks"):
        return {"error": "Either text or blocks is required"}

    body: Dict[str, Any] = {
        "channel": channel_id,
        "text": text or "",
        "mrkdwn": args.get("mrkdwn", True)
    }
    if args.get("thread_ts"):
        body["thread_ts"] = args.get("thread_ts")
        if args.get("reply_broadcast"):
            body["reply_broadcast"] = True
    if args.get("blocks"):
        body["blocks"] = args.get("blocks")

    res = await slack_api_request("chat.postMessage", method="POST", json_body=body)
    if "error" in res:
        return res

    return {
        "status": "message_sent",
        "channel": res.get("channel"),
        "ts": res.get("ts"),
        "message": res.get("message")
    }

async def tool_slack_get_channel_history(args: Dict[str, Any]) -> Dict[str, Any]:
    """Fetch recent message history from a channel."""
    channel_id = args.get("channel_id")
    if not channel_id:
        return {"error": "channel_id is required"}

    limit = min(int(args.get("limit", 50)), 200)
    params: Dict[str, Any] = {
        "channel": channel_id,
        "limit": limit
    }
    if args.get("oldest"):
        params["oldest"] = str(args.get("oldest"))
    if args.get("latest"):
        params["latest"] = str(args.get("latest"))
    if args.get("inclusive") is not None:
        params["inclusive"] = str(args.get("inclusive")).lower()

    res = await slack_api_request("conversations.history", method="GET", params=params)
    if "error" in res:
        return res

    messages = []
    for m in res.get("messages", []):
        messages.append({
            "type": m.get("type"),
            "user": m.get("user"),
            "text": m.get("text"),
            "ts": m.get("ts"),
            "thread_ts": m.get("thread_ts"),
            "reply_count": m.get("reply_count", 0),
            "reactions": m.get("reactions", [])
        })

    return {
        "channel_id": channel_id,
        "messages": messages,
        "has_more": res.get("has_more", False)
    }

async def tool_slack_get_thread_replies(args: Dict[str, Any]) -> Dict[str, Any]:
    """Fetch all replies in a message thread."""
    channel_id = args.get("channel_id")
    thread_ts = args.get("thread_ts")
    if not channel_id or not thread_ts:
        return {"error": "Both channel_id and thread_ts are required"}

    limit = min(int(args.get("limit", 50)), 200)
    params = {
        "channel": channel_id,
        "ts": thread_ts,
        "limit": limit
    }
    res = await slack_api_request("conversations.replies", method="GET", params=params)
    if "error" in res:
        return res
    return {
        "channel_id": channel_id,
        "thread_ts": thread_ts,
        "messages": res.get("messages", []),
        "has_more": res.get("has_more", False)
    }

async def tool_slack_update_message(args: Dict[str, Any]) -> Dict[str, Any]:
    """Edit an existing message previously sent by the bot."""
    channel_id = args.get("channel_id")
    ts = args.get("ts")
    text = args.get("text")
    if not channel_id or not ts or not text:
        return {"error": "channel_id, ts, and text are required"}

    body: Dict[str, Any] = {
        "channel": channel_id,
        "ts": ts,
        "text": text
    }
    if args.get("blocks"):
        body["blocks"] = args.get("blocks")

    res = await slack_api_request("chat.update", method="POST", json_body=body)
    if "error" in res:
        return res
    return {
        "status": "message_updated",
        "channel": res.get("channel"),
        "ts": res.get("ts"),
        "text": res.get("text")
    }

async def tool_slack_delete_message(args: Dict[str, Any]) -> Dict[str, Any]:
    """Delete a message from a channel."""
    channel_id = args.get("channel_id")
    ts = args.get("ts")
    if not channel_id or not ts:
        return {"error": "channel_id and ts are required"}

    body = {"channel": channel_id, "ts": ts}
    res = await slack_api_request("chat.delete", method="POST", json_body=body)
    if "error" in res:
        return res
    return {"status": "message_deleted", "channel": channel_id, "ts": ts}

async def tool_slack_add_reaction(args: Dict[str, Any]) -> Dict[str, Any]:
    """Add an emoji reaction to a message."""
    channel_id = args.get("channel_id")
    timestamp = args.get("timestamp")
    name = args.get("name", "").strip(":")
    if not channel_id or not timestamp or not name:
        return {"error": "channel_id, timestamp, and name (emoji name) are required"}

    body = {
        "channel": channel_id,
        "timestamp": timestamp,
        "name": name
    }
    res = await slack_api_request("reactions.add", method="POST", json_body=body)
    if "error" in res:
        return res
    return {"status": "reaction_added", "emoji": name, "timestamp": timestamp}

async def tool_slack_remove_reaction(args: Dict[str, Any]) -> Dict[str, Any]:
    """Remove an emoji reaction from a message."""
    channel_id = args.get("channel_id")
    timestamp = args.get("timestamp")
    name = args.get("name", "").strip(":")
    if not channel_id or not timestamp or not name:
        return {"error": "channel_id, timestamp, and name (emoji name) are required"}

    body = {
        "channel": channel_id,
        "timestamp": timestamp,
        "name": name
    }
    res = await slack_api_request("reactions.remove", method="POST", json_body=body)
    if "error" in res:
        return res
    return {"status": "reaction_removed", "emoji": name, "timestamp": timestamp}

async def tool_slack_list_users(args: Dict[str, Any]) -> Dict[str, Any]:
    """List members of the workspace."""
    limit = min(int(args.get("limit", 100)), 1000)
    cursor = args.get("cursor")
    params: Dict[str, Any] = {"limit": limit}
    if cursor:
        params["cursor"] = cursor

    res = await slack_api_request("users.list", method="GET", params=params)
    if "error" in res:
        return res

    members = []
    for m in res.get("members", []):
        if m.get("deleted", False):
            continue
        members.append({
            "id": m.get("id"),
            "name": m.get("name"),
            "real_name": m.get("real_name"),
            "is_bot": m.get("is_bot", False),
            "is_admin": m.get("is_admin", False),
            "is_owner": m.get("is_owner", False),
            "tz": m.get("tz"),
            "email": m.get("profile", {}).get("email")
        })

    return {
        "members": members,
        "next_cursor": res.get("response_metadata", {}).get("next_cursor")
    }

async def tool_slack_get_user_info(args: Dict[str, Any]) -> Dict[str, Any]:
    """Get full profile details for a specific Slack user."""
    user_id = args.get("user_id")
    if not user_id:
        return {"error": "user_id is required"}

    params = {"user": user_id}
    res = await slack_api_request("users.info", method="GET", params=params)
    if "error" in res:
        return res
    return {"user": res.get("user")}

async def tool_slack_get_user_presence(args: Dict[str, Any]) -> Dict[str, Any]:
    """Check online/away presence status of a Slack user."""
    user_id = args.get("user_id")
    if not user_id:
        return {"error": "user_id is required"}

    params = {"user": user_id}
    res = await slack_api_request("users.getPresence", method="GET", params=params)
    if "error" in res:
        return res
    return {
        "user_id": user_id,
        "presence": res.get("presence"),
        "online": res.get("online", False),
        "auto_away": res.get("auto_away", False)
    }

async def tool_slack_search_messages(args: Dict[str, Any]) -> Dict[str, Any]:
    """Search messages across the workspace (Requires user token 'xoxp-')."""
    query = args.get("query")
    if not query:
        return {"error": "query string is required"}

    params = {
        "query": query,
        "count": min(int(args.get("count", 20)), 100),
        "sort": args.get("sort", "timestamp")
    }
    # Uses user token if available
    res = await slack_api_request("search.messages", method="GET", params=params, use_user_token=True)
    if "error" in res:
        return res
    return {"messages": res.get("messages", {})}

async def tool_slack_upload_file(args: Dict[str, Any]) -> Dict[str, Any]:
    """
    Upload a file or raw text snippet to a Slack channel using the modern Slack Uploads API
    (files.getUploadURLExternal -> upload -> files.completeUploadExternal).
    """
    channel_id = args.get("channel_id")
    filename = args.get("filename")
    content = args.get("content")
    file_path = args.get("file_path")
    title = args.get("title", filename)
    initial_comment = args.get("initial_comment", "")

    if not channel_id or not filename:
        return {"error": "channel_id and filename are required"}

    file_bytes: bytes = b""
    if file_path:
        if not os.path.exists(file_path):
            return {"error": f"Local file not found at path: {file_path}"}
        with open(file_path, "rb") as f:
            file_bytes = f.read()
    elif content is not None:
        file_bytes = content.encode("utf-8")
    else:
        return {"error": "Either file_path or content must be provided"}

    file_length = len(file_bytes)

    # Step 1: Get external upload URL
    params = {
        "filename": filename,
        "length": file_length
    }
    url_res = await slack_api_request("files.getUploadURLExternal", method="GET", params=params)
    if "error" in url_res:
        return url_res

    upload_url = url_res.get("upload_url")
    file_id = url_res.get("file_id")

    if not upload_url or not file_id:
        return {"error": "Failed to obtain upload URL from Slack"}

    # Step 2: Upload file bytes to the provided presigned URL
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            put_res = await client.post(upload_url, content=file_bytes)
            if put_res.status_code not in (200, 201):
                return {"error": f"Failed to upload file bytes to presigned URL (HTTP {put_res.status_code})"}
    except Exception as e:
        return {"error": f"Error during binary upload: {e}"}

    # Step 3: Complete upload and share to channel
    complete_body: Dict[str, Any] = {
        "files": [{"id": file_id, "title": title}],
        "channel_id": channel_id
    }
    if initial_comment:
        complete_body["initial_comment"] = initial_comment

    complete_res = await slack_api_request("files.completeUploadExternal", method="POST", json_body=complete_body)
    if "error" in complete_res:
        return complete_res

    return {
        "status": "file_uploaded",
        "file_id": file_id,
        "filename": filename,
        "channel": channel_id,
        "files": complete_res.get("files")
    }

# -- Tool Registry & Schemas -------------------------------------------------

TOOLS = [
    {
        "name": "slack_check_auth",
        "description": "Verify Slack Bot/User authentication credentials and check connection to the workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "required": []
        }
    },
    {
        "name": "slack_list_channels",
        "description": "List public or private channels in the Slack workspace with pagination.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "types": {
                    "type": "string",
                    "description": "Comma-separated list of channel types: 'public_channel', 'private_channel'. Default: 'public_channel,private_channel'."
                },
                "exclude_archived": {
                    "type": "boolean",
                    "description": "Whether to exclude archived channels from results. Default: true."
                },
                "limit": {
                    "type": "integer",
                    "description": "Max channels to return (1-1000). Default: 100."
                },
                "cursor": {
                    "type": "string",
                    "description": "Paginate through collections by setting cursor from next_cursor."
                }
            },
            "required": []
        }
    },
    {
        "name": "slack_get_channel_info",
        "description": "Get detailed metadata, topic, purpose, and member count for a specific Slack channel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel_id": {
                    "type": "string",
                    "description": "The unique ID of the Slack channel (e.g. 'C0123456789')."
                },
                "include_num_members": {
                    "type": "boolean",
                    "description": "Whether to include the count of members in the channel. Default: true."
                }
            },
            "required": ["channel_id"]
        }
    },
    {
        "name": "slack_create_channel",
        "description": "Create a new public or private Slack channel in the workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Name of the channel (lowercase, no spaces, e.g. 'project-updates')."
                },
                "is_private": {
                    "type": "boolean",
                    "description": "Whether the channel should be private. Default: false."
                }
            },
            "required": ["name"]
        }
    },
    {
        "name": "slack_join_channel",
        "description": "Join an existing public channel in the workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel_id": {
                    "type": "string",
                    "description": "The ID of the channel to join."
                }
            },
            "required": ["channel_id"]
        }
    },
    {
        "name": "slack_leave_channel",
        "description": "Leave a Slack channel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel_id": {
                    "type": "string",
                    "description": "The ID of the channel to leave."
                }
            },
            "required": ["channel_id"]
        }
    },
    {
        "name": "slack_archive_channel",
        "description": "Archive a Slack channel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel_id": {
                    "type": "string",
                    "description": "The ID of the channel to archive."
                }
            },
            "required": ["channel_id"]
        }
    },
    {
        "name": "slack_post_message",
        "description": "Send a text message, rich Block Kit layout, or threaded reply to a Slack channel or DM.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel_id": {
                    "type": "string",
                    "description": "Channel ID, private group ID, or user ID (for DM) to post to."
                },
                "text": {
                    "type": "string",
                    "description": "The message body text (supports standard Slack markdown formatting)."
                },
                "thread_ts": {
                    "type": "string",
                    "description": "Optional timestamp of the parent message to reply in a thread."
                },
                "reply_broadcast": {
                    "type": "boolean",
                    "description": "Used with thread_ts: also send reply to the main channel. Default: false."
                },
                "blocks": {
                    "type": "array",
                    "description": "Optional list of Slack Block Kit structured UI components.",
                    "items": {"type": "object"}
                },
                "mrkdwn": {
                    "type": "boolean",
                    "description": "Whether to parse markdown syntax. Default: true."
                }
            },
            "required": ["channel_id", "text"]
        }
    },
    {
        "name": "slack_get_channel_history",
        "description": "Fetch recent messages from a channel with optional timestamp range filters.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel_id": {
                    "type": "string",
                    "description": "Channel ID to read messages from."
                },
                "limit": {
                    "type": "integer",
                    "description": "Number of messages to retrieve (default: 50, max: 200)."
                },
                "oldest": {
                    "type": "string",
                    "description": "Only messages after this Unix timestamp (e.g. '1609459200.000000')."
                },
                "latest": {
                    "type": "string",
                    "description": "Only messages before this Unix timestamp."
                },
                "inclusive": {
                    "type": "boolean",
                    "description": "Include messages with oldest/latest timestamps. Default: false."
                }
            },
            "required": ["channel_id"]
        }
    },
    {
        "name": "slack_get_thread_replies",
        "description": "Fetch all replies to a specific parent message thread.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel_id": {
                    "type": "string",
                    "description": "Channel ID where the thread exists."
                },
                "thread_ts": {
                    "type": "string",
                    "description": "Unique timestamp of the parent message."
                },
                "limit": {
                    "type": "integer",
                    "description": "Max replies to return (default: 50, max: 200)."
                }
            },
            "required": ["channel_id", "thread_ts"]
        }
    },
    {
        "name": "slack_update_message",
        "description": "Edit or update an existing message previously posted in a channel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel_id": {
                    "type": "string",
                    "description": "Channel ID containing the message."
                },
                "ts": {
                    "type": "string",
                    "description": "Timestamp identifier of the message to edit."
                },
                "text": {
                    "type": "string",
                    "description": "New updated text content."
                },
                "blocks": {
                    "type": "array",
                    "description": "Optional updated Block Kit layout.",
                    "items": {"type": "object"}
                }
            },
            "required": ["channel_id", "ts", "text"]
        }
    },
    {
        "name": "slack_delete_message",
        "description": "Delete a message from a Slack channel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel_id": {
                    "type": "string",
                    "description": "Channel ID containing the message."
                },
                "ts": {
                    "type": "string",
                    "description": "Timestamp identifier of the message to delete."
                }
            },
            "required": ["channel_id", "ts"]
        }
    },
    {
        "name": "slack_add_reaction",
        "description": "Add an emoji reaction to a specific message in a channel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel_id": {
                    "type": "string",
                    "description": "Channel ID where the message is located."
                },
                "timestamp": {
                    "type": "string",
                    "description": "Timestamp of the target message."
                },
                "name": {
                    "type": "string",
                    "description": "Emoji name without colons (e.g. 'thumbsup', 'rocket', 'eyes', 'white_check_mark')."
                }
            },
            "required": ["channel_id", "timestamp", "name"]
        }
    },
    {
        "name": "slack_remove_reaction",
        "description": "Remove an emoji reaction from a message.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel_id": {
                    "type": "string",
                    "description": "Channel ID where the message is located."
                },
                "timestamp": {
                    "type": "string",
                    "description": "Timestamp of the target message."
                },
                "name": {
                    "type": "string",
                    "description": "Emoji name to remove without colons."
                }
            },
            "required": ["channel_id", "timestamp", "name"]
        }
    },
    {
        "name": "slack_list_users",
        "description": "List members of the workspace, including names, emails, roles, and timezones.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "description": "Max users to return (default: 100, max: 1000)."
                },
                "cursor": {
                    "type": "string",
                    "description": "Cursor for next page of users."
                }
            },
            "required": []
        }
    },
    {
        "name": "slack_get_user_info",
        "description": "Fetch detailed profile and metadata for a specific Slack user.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "user_id": {
                    "type": "string",
                    "description": "User ID (e.g. 'U0123456789')."
                }
            },
            "required": ["user_id"]
        }
    },
    {
        "name": "slack_get_user_presence",
        "description": "Check if a specific Slack user is currently active or away.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "user_id": {
                    "type": "string",
                    "description": "User ID to query presence for."
                }
            },
            "required": ["user_id"]
        }
    },
    {
        "name": "slack_search_messages",
        "description": "Search messages across the workspace (Requires user token 'xoxp-' or search:read scope).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query keywords, filters (e.g. 'in:#general deployment', 'from:@saurabh')."
                },
                "count": {
                    "type": "integer",
                    "description": "Number of results to return (default: 20, max: 100)."
                },
                "sort": {
                    "type": "string",
                    "description": "Sort order: 'score' or 'timestamp'. Default: 'timestamp'."
                }
            },
            "required": ["query"]
        }
    },
    {
        "name": "slack_upload_file",
        "description": "Upload a text snippet, code file, or binary file to a Slack channel using the modern Slack Uploads API.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "channel_id": {
                    "type": "string",
                    "description": "Channel ID to share the uploaded file in."
                },
                "filename": {
                    "type": "string",
                    "description": "Name of the file including extension (e.g. 'report.txt', 'script.py')."
                },
                "content": {
                    "type": "string",
                    "description": "Raw string content to upload as a file (if uploading text directly)."
                },
                "file_path": {
                    "type": "string",
                    "description": "Path to a local file on disk to upload."
                },
                "title": {
                    "type": "string",
                    "description": "Optional human-readable title for the file."
                },
                "initial_comment": {
                    "type": "string",
                    "description": "Optional message to accompany the file upload in the channel."
                }
            },
            "required": ["channel_id", "filename"]
        }
    }
]

TOOL_HANDLERS = {
    "slack_check_auth": tool_slack_check_auth,
    "slack_list_channels": tool_slack_list_channels,
    "slack_get_channel_info": tool_slack_get_channel_info,
    "slack_create_channel": tool_slack_create_channel,
    "slack_join_channel": tool_slack_join_channel,
    "slack_leave_channel": tool_slack_leave_channel,
    "slack_archive_channel": tool_slack_archive_channel,
    "slack_post_message": tool_slack_post_message,
    "slack_get_channel_history": tool_slack_get_channel_history,
    "slack_get_thread_replies": tool_slack_get_thread_replies,
    "slack_update_message": tool_slack_update_message,
    "slack_delete_message": tool_slack_delete_message,
    "slack_add_reaction": tool_slack_add_reaction,
    "slack_remove_reaction": tool_slack_remove_reaction,
    "slack_list_users": tool_slack_list_users,
    "slack_get_user_info": tool_slack_get_user_info,
    "slack_get_user_presence": tool_slack_get_user_presence,
    "slack_search_messages": tool_slack_search_messages,
    "slack_upload_file": tool_slack_upload_file
}

async def handle_tool_call(tool_name: str, tool_args: Dict[str, Any]) -> Any:
    """Route tool call to the corresponding handler."""
    handler = TOOL_HANDLERS.get(tool_name)
    if not handler:
        raise ValueError(f"Unknown Slack tool: '{tool_name}'")
    return await handler(tool_args)

# -- JSON-RPC 2.0 Message Processor ------------------------------------------

async def process_mcp_message(msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Process a single JSON-RPC 2.0 MCP message."""
    msg_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params", {})

    # Initial handshake
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {
                    "tools": {
                        "listChanged": False
                    }
                },
                "serverInfo": {
                    "name": "slack-mcp-server",
                    "version": "1.0.0"
                }
            }
        }

    # Initialized notification
    elif method == "notifications/initialized":
        return None

    # Tools discovery
    elif method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "tools": TOOLS
            }
        }

    # Tool execution
    elif method == "tools/call":
        tool_name = params.get("name", "")
        tool_args = params.get("arguments", {})

        is_error = False
        try:
            result_data = await handle_tool_call(tool_name, tool_args)
            if isinstance(result_data, dict) and "error" in result_data:
                is_error = True
        except Exception as e:
            is_error = True
            result_data = {"error": str(e)}

        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(result_data, indent=2)
                    }
                ],
                "isError": is_error
            }
        }

    # Ping / keep-alive
    elif method == "ping":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {}
        }

    # Unknown method
    else:
        if msg_id is not None:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {
                    "code": -32601,
                    "message": f"Method not found: {method}"
                }
            }
        return None

# -- Main Event Loop ---------------------------------------------------------

async def main():
    # Diagnostic test mode: python3 slack_mcp_server.py --test
    if len(sys.argv) > 1 and sys.argv[1] == "--test":
        print("=" * 60)
        print("Slack MCP Server Diagnostic Test")
        print("=" * 60)
        token = get_slack_bot_token()
        if token:
            masked = token[:9] + "..." + token[-4:] if len(token) > 13 else "EXISTS"
            print(f"✓ SLACK_BOT_TOKEN detected: {masked}")
        else:
            print("⚠ SLACK_BOT_TOKEN: Not set (Will require SLACK_BOT_TOKEN at runtime)")

        user_token = get_slack_user_token()
        if user_token:
            masked_u = user_token[:9] + "..." + user_token[-4:] if len(user_token) > 13 else "EXISTS"
            print(f"✓ SLACK_USER_TOKEN detected: {masked_u}")
        else:
            print("ℹ SLACK_USER_TOKEN: Not set (Optional, needed for search:read)")

        print(f"\nTotal Registered Tools: {len(TOOLS)}")
        for idx, t in enumerate(TOOLS, 1):
            print(f"  {idx:2d}. {t['name']:<26} - {t['description'][:50]}...")

        print("\nTesting in-memory JSON-RPC handshake...")
        init_res = await process_mcp_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        assert init_res["result"]["serverInfo"]["name"] == "slack-mcp-server"
        print("✓ JSON-RPC 'initialize' passed.")

        tools_res = await process_mcp_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        assert len(tools_res["result"]["tools"]) == len(TOOLS)
        print(f"✓ JSON-RPC 'tools/list' returned {len(tools_res['result']['tools'])} tools.")

        print("\nTesting tool call error handling without token...")
        auth_call_res = await process_mcp_message({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "slack_check_auth", "arguments": {}}
        })
        print("✓ Response received:")
        print(auth_call_res["result"]["content"][0]["text"])

        print("\nAll initial tests PASSED successfully!")
        sys.exit(0)

    logger.info("Slack MCP Server running on stdio JSON-RPC 2.0. Waiting for client messages...")
    loop = asyncio.get_event_loop()
    reader = asyncio.StreamReader()
    protocol = asyncio.StreamReaderProtocol(reader)
    await loop.connect_read_pipe(lambda: protocol, sys.stdin)

    while True:
        line = await reader.readline()
        if not line:
            break
        raw_text = line.decode().strip()
        if not raw_text:
            continue
        try:
            msg = json.loads(raw_text)
            response = await process_mcp_message(msg)
            if response:
                sys.stdout.write(json.dumps(response) + "\n")
                sys.stdout.flush()
        except json.JSONDecodeError:
            logger.warning("Malformed JSON received: %s", raw_text[:100])
        except Exception as e:
            logger.error("Unexpected error in message loop: %s", e)

if __name__ == "__main__":
    asyncio.run(main())
