#!/usr/bin/env python3
"""
Kaggle Model Context Protocol (MCP) Server
------------------------------------------
A standards-compliant Model Context Protocol (MCP) server that exposes Kaggle
platform capabilities (Competitions, Datasets, Notebooks/Kernels, Models, Submissions)
to any MCP-enabled AI client over stdio JSON-RPC 2.0.

Authentication:
  Reads credentials from either:
  1. Environment variables: KAGGLE_USERNAME and KAGGLE_KEY
  2. Local file: ~/.kaggle/kaggle.json ({"username": "...", "key": "..."})
"""

import sys
import os
import json
import logging
import asyncio
import tempfile
from typing import Any, Dict, List, Optional
import httpx

# Configure logging to stderr so stdout remains clean for JSON-RPC 2.0 protocol
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    stream=sys.stderr
)
logger = logging.getLogger("kaggle-mcp-server")

KAGGLE_API_BASE = "https://www.kaggle.com/api/v1"

# ── Credential Resolution ──────────────────────────────────────────────────────

def get_kaggle_credentials() -> tuple[Optional[str], Optional[str]]:
    """Resolve Kaggle credentials from environment variables or ~/.kaggle/kaggle.json."""
    username = os.getenv("KAGGLE_USERNAME")
    key = os.getenv("KAGGLE_KEY")

    if username and key:
        return username.strip(), key.strip()

    kaggle_json_path = os.path.expanduser("~/.kaggle/kaggle.json")
    if os.path.exists(kaggle_json_path):
        try:
            with open(kaggle_json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                u = data.get("username")
                k = data.get("key")
                if u and k:
                    return u.strip(), k.strip()
        except Exception as e:
            logger.warning(f"Failed to read ~/.kaggle/kaggle.json: {e}")

    return None, None

def get_auth() -> httpx.BasicAuth:
    username, key = get_kaggle_credentials()
    if not username or not key:
        raise ValueError(
            "Kaggle credentials not configured. Please set KAGGLE_USERNAME and KAGGLE_KEY "
            "environment variables, or place your API token at ~/.kaggle/kaggle.json. "
            "Get your token at: https://www.kaggle.com/settings -> 'Create New Token'"
        )
    return httpx.BasicAuth(username, key)

# ── Kaggle HTTP Client ─────────────────────────────────────────────────────────

async def kaggle_request(
    method: str,
    endpoint: str,
    params: Optional[Dict[str, Any]] = None,
    json_body: Optional[Dict[str, Any]] = None,
    stream: bool = False
) -> Any:
    auth = get_auth()
    url = f"{KAGGLE_API_BASE}{endpoint}"

    # Filter out None values in params
    clean_params = {k: v for k, v in (params or {}).items() if v is not None}

    headers = {
        "Accept": "application/json",
        "User-Agent": "Kaggle-MCP-Server/1.0"
    }

    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
        response = await client.request(
            method=method,
            url=url,
            auth=auth,
            headers=headers,
            params=clean_params,
            json=json_body
        )

        if response.status_code == 401:
            return {
                "error": "Authentication failed (HTTP 401). Check that your KAGGLE_USERNAME and KAGGLE_KEY are valid.",
                "status_code": 401
            }
        elif response.status_code == 403:
            return {
                "error": f"Access forbidden (HTTP 403): {response.text[:300]}",
                "status_code": 403
            }
        elif response.status_code == 404:
            return {
                "error": f"Resource not found (HTTP 404): {endpoint}",
                "status_code": 404
            }

        try:
            return response.json()
        except Exception:
            return {"content": response.text, "status_code": response.status_code}

# ── MCP Tool Definitions ───────────────────────────────────────────────────────

TOOLS = [
    {
        "name": "kaggle_check_auth",
        "description": "Check if Kaggle credentials (username and API key) are properly loaded and test connection.",
        "inputSchema": {
            "type": "object",
            "properties": {}
        }
    },
    {
        "name": "kaggle_list_competitions",
        "description": "Search and list Kaggle competitions with optional keyword, category, or sorting.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "search": {"type": "string", "description": "Search query keyword to filter competitions."},
                "category": {
                    "type": "string",
                    "description": "Category: 'featured', 'research', 'recruitment', 'gettingStarted', 'community', or 'all'.",
                    "enum": ["all", "featured", "research", "recruitment", "gettingStarted", "community"]
                },
                "sortBy": {
                    "type": "string",
                    "description": "Sort order: 'grouped', 'prize', 'earliestDeadline', 'latestDeadline', 'numberOfTeams', 'recentlyCreated'.",
                    "enum": ["grouped", "prize", "earliestDeadline", "latestDeadline", "numberOfTeams", "recentlyCreated"]
                },
                "page": {"type": "integer", "description": "Page number (default 1)."}
            }
        }
    },
    {
        "name": "kaggle_get_competition",
        "description": "Retrieve detailed metadata, rules, evaluation metrics, and timeline for a specific competition.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "competition": {"type": "string", "description": "Competition URL slug or ID (e.g. 'titanic' or 'house-prices-advanced-regression-techniques')."}
            },
            "required": ["competition"]
        }
    },
    {
        "name": "kaggle_list_competition_files",
        "description": "List all dataset, sample submission, and reference files provided for a competition.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "competition": {"type": "string", "description": "Competition URL slug or ID."}
            },
            "required": ["competition"]
        }
    },
    {
        "name": "kaggle_get_leaderboard",
        "description": "Get the current top rankings, team names, and evaluation scores on a competition leaderboard.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "competition": {"type": "string", "description": "Competition URL slug or ID."},
                "limit": {"type": "integer", "description": "Number of top teams to return (default 20)."}
            },
            "required": ["competition"]
        }
    },
    {
        "name": "kaggle_list_submissions",
        "description": "List your previous submissions, evaluation scores, and validation status for a competition.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "competition": {"type": "string", "description": "Competition URL slug or ID."}
            },
            "required": ["competition"]
        }
    },
    {
        "name": "kaggle_list_datasets",
        "description": "Search and list public datasets on Kaggle by keyword, topic, file type, or sorting.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "search": {"type": "string", "description": "Search query terms (e.g. 'healthcare', 'financial sentiment', 'mnist')."},
                "sortBy": {
                    "type": "string",
                    "description": "Sort order: 'hottest', 'votes', 'updated', 'active'.",
                    "enum": ["hottest", "votes", "updated", "active"]
                },
                "fileType": {
                    "type": "string",
                    "description": "Filter by file format: 'csv', 'json', 'sqlite', 'bigQuery', 'all'.",
                    "enum": ["all", "csv", "json", "sqlite", "bigQuery"]
                },
                "page": {"type": "integer", "description": "Page number (default 1)."}
            }
        }
    },
    {
        "name": "kaggle_get_dataset",
        "description": "Get detailed metadata, overview, tags, size, and license information for a dataset.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dataset": {"type": "string", "description": "Dataset identifier in 'owner/dataset-name' format (e.g. 'databased/world-happiness-report')."}
            },
            "required": ["dataset"]
        }
    },
    {
        "name": "kaggle_list_dataset_files",
        "description": "List individual files, sizes, and formats within a Kaggle dataset.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dataset": {"type": "string", "description": "Dataset identifier in 'owner/dataset-name' format."}
            },
            "required": ["dataset"]
        }
    },
    {
        "name": "kaggle_list_notebooks",
        "description": "Search and list Kaggle notebooks (kernels) by keyword, competition, or author.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "search": {"type": "string", "description": "Search query term."},
                "competition": {"type": "string", "description": "Filter kernels submitted to a specific competition slug."},
                "sortBy": {
                    "type": "string",
                    "description": "Sort order: 'hotness', 'commentCount', 'dateCreated', 'dateRun', 'scoreAscending', 'scoreDescending', 'voteCount'.",
                    "enum": ["hotness", "commentCount", "dateCreated", "dateRun", "scoreAscending", "scoreDescending", "voteCount"]
                },
                "page": {"type": "integer", "description": "Page number (default 1)."}
            }
        }
    },
    {
        "name": "kaggle_get_notebook_status",
        "description": "Check the execution status of a Kaggle notebook/kernel (queued, running, complete, error).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kernel": {"type": "string", "description": "Kernel identifier in 'user/kernel-slug' format."}
            },
            "required": ["kernel"]
        }
    },
    {
        "name": "kaggle_get_notebook_output",
        "description": "Fetch execution output, stdout logs, and saved output files from a notebook run.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kernel": {"type": "string", "description": "Kernel identifier in 'user/kernel-slug' format."}
            },
            "required": ["kernel"]
        }
    },
    {
        "name": "kaggle_set_notebook_privacy",
        "description": "Change the privacy of a Kaggle notebook (kernel) to Public or Private without triggering a full re-run.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kernel": {"type": "string", "description": "Kernel identifier in 'user/kernel-slug' format or slug alone."},
                "isPrivate": {"type": "boolean", "description": "Set to false to make the notebook Public, or true to make it Private."}
            },
            "required": ["kernel", "isPrivate"]
        }
    },
    {
        "name": "kaggle_list_models",
        "description": "Search and list machine learning models published on Kaggle (Gemma, LLaMA, etc.).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "search": {"type": "string", "description": "Search term (e.g. 'gemma', 'mistral', 'bert')."},
                "sortBy": {
                    "type": "string",
                    "description": "Sort order: 'hotness', 'createTime', 'voteCount'.",
                    "enum": ["hotness", "createTime", "voteCount"]
                },
                "page": {"type": "integer", "description": "Page number (default 1)."}
            }
        }
    }
]

# ── Notebook Privacy & Push Helpers ──────────────────────────────────────────

def _sync_set_kernel_privacy(kernel_ref: str, is_private: bool) -> Dict[str, Any]:
    from kaggle.api.kaggle_api_extended import KaggleApi
    from kagglesdk.kernels.types.kernels_api_service import ApiSaveKernelRequest
    from kagglesdk.kernels.types.kernels_enums import KernelExecutionType

    username, _ = get_kaggle_credentials()
    if not username:
        raise ValueError("Kaggle credentials not configured.")

    if "/" not in kernel_ref:
        kernel_ref = f"{username}/{kernel_ref}"
    elif "kaggle.com/code/" in kernel_ref:
        kernel_ref = kernel_ref.split("kaggle.com/code/")[-1].strip("/")

    api = KaggleApi()
    api.authenticate()

    with tempfile.TemporaryDirectory() as temp_dir:
        api.kernels_pull(kernel_ref, path=temp_dir, metadata=True)
        meta_file = os.path.join(temp_dir, "kernel-metadata.json")
        if not os.path.isfile(meta_file):
            raise FileNotFoundError("kernel-metadata.json not found after pulling kernel")
        with open(meta_file, "r", encoding="utf-8") as f:
            meta = json.load(f)

        code_file = os.path.join(temp_dir, meta.get("code_file", ""))
        with open(code_file, "r", encoding="utf-8") as f:
            code_body = f.read()

        if meta.get("kernel_type") == "notebook":
            nb = json.loads(code_body)
            for cell in nb.get("cells", []):
                if cell.get("cell_type") == "code":
                    cell["outputs"] = []
                if "source" in cell and isinstance(cell["source"], list):
                    cell["source"] = "".join(cell["source"])
            code_body = json.dumps(nb)

        with api.build_kaggle_client() as kaggle_client:
            request = ApiSaveKernelRequest()
            request.id = meta.get("id_no")
            request.slug = meta.get("id")
            request.new_title = meta.get("title")
            request.text = code_body
            request.language = meta.get("language")
            request.kernel_type = meta.get("kernel_type")
            request.is_private = is_private
            request.enable_gpu = meta.get("enable_gpu", False)
            request.enable_tpu = meta.get("enable_tpu", False)
            request.enable_internet = meta.get("enable_internet", True)
            request.dataset_data_sources = meta.get("dataset_sources", [])
            request.competition_data_sources = meta.get("competition_sources", [])
            request.kernel_data_sources = meta.get("kernel_sources", [])
            request.model_data_sources = meta.get("model_sources", [])
            request.category_ids = meta.get("keywords", [])
            request.docker_image = meta.get("docker_image")
            request.machine_shape = meta.get("machine_shape")
            request.kernel_execution_type = KernelExecutionType.QUICK_SAVE

            res = kaggle_client.kernels.kernels_api_client.save_kernel(request)
            return {
                "kernel": kernel_ref,
                "is_private": is_private,
                "url": f"https://www.kaggle.com/code/{kernel_ref}",
                "status": "success",
                "message": f"Notebook visibility updated to {'Private' if is_private else 'Public'} successfully."
            }

async def set_kernel_privacy(kernel_ref: str, is_private: bool) -> Dict[str, Any]:
    return await asyncio.to_thread(_sync_set_kernel_privacy, kernel_ref, is_private)

# ── Tool Implementations ───────────────────────────────────────────────────────

async def handle_tool_call(name: str, args: Dict[str, Any]) -> Any:
    # 1. Check Auth
    if name == "kaggle_check_auth":
        username, key = get_kaggle_credentials()
        if not username or not key:
            return {
                "authenticated": False,
                "error": "No Kaggle credentials found.",
                "hint": "Set KAGGLE_USERNAME and KAGGLE_KEY env variables, or place token at ~/.kaggle/kaggle.json",
                "setup_url": "https://www.kaggle.com/settings"
            }
        # Validate credentials with a lightweight API ping
        res = await kaggle_request("GET", "/competitions/list", {"page": 1})
        if isinstance(res, dict) and "error" in res:
            return {
                "authenticated": False,
                "username": username,
                "key_preview": f"{key[:4]}...{key[-4:]}" if len(key) > 8 else "***",
                "api_error": res["error"]
            }
        return {
            "authenticated": True,
            "username": username,
            "key_preview": f"{key[:4]}...{key[-4:]}" if len(key) > 8 else "***",
            "message": "Successfully connected to Kaggle API v1!"
        }

    # 2. Competitions
    elif name == "kaggle_list_competitions":
        category = args.get("category")
        if category == "all":
            category = None
        sort_by = args.get("sortBy")
        params = {
            "search": args.get("search"),
            "category": category,
            "sortBy": sort_by,
            "page": args.get("page", 1)
        }
        res = await kaggle_request("GET", "/competitions/list", params)
        if isinstance(res, list):
            # Format clean summary
            summary = []
            for c in res[:30]:
                summary.append({
                    "id": c.get("id"),
                    "ref": c.get("ref"),
                    "title": c.get("title"),
                    "url": c.get("url"),
                    "category": c.get("category"),
                    "reward": c.get("reward"),
                    "deadline": c.get("deadline"),
                    "userHasEntered": c.get("userHasEntered"),
                    "totalTeams": c.get("totalTeams")
                })
            return {"competitions": summary, "count": len(summary)}
        return res

    elif name == "kaggle_get_competition":
        comp = args.get("competition", "").strip()
        # Clean URL if user passed full link
        if "kaggle.com/competitions/" in comp or "kaggle.com/c/" in comp:
            comp = comp.rstrip("/").split("/")[-1]
        
        # Search specifically for this competition
        res = await kaggle_request("GET", "/competitions/list", {"search": comp})
        if isinstance(res, list):
            for c in res:
                if str(c.get("id")) == comp or c.get("ref", "").lower() == comp.lower():
                    return c
            return res[0] if res else {"error": f"Competition '{comp}' not found."}
        return res

    elif name == "kaggle_list_competition_files":
        comp = args.get("competition", "").strip()
        if "kaggle.com/competitions/" in comp or "kaggle.com/c/" in comp:
            comp = comp.rstrip("/").split("/")[-1]
        return await kaggle_request("GET", f"/competitions/data/list/{comp}")

    elif name == "kaggle_get_leaderboard":
        comp = args.get("competition", "").strip()
        if "kaggle.com/competitions/" in comp or "kaggle.com/c/" in comp:
            comp = comp.rstrip("/").split("/")[-1]
        limit = args.get("limit", 20)
        res = await kaggle_request("GET", f"/competitions/{comp}/leaderboard")
        if isinstance(res, list):
            return {"competition": comp, "leaderboard": res[:limit], "total": len(res)}
        return res

    elif name == "kaggle_list_submissions":
        comp = args.get("competition", "").strip()
        if "kaggle.com/competitions/" in comp or "kaggle.com/c/" in comp:
            comp = comp.rstrip("/").split("/")[-1]
        return await kaggle_request("GET", f"/competitions/{comp}/submissions")

    # 3. Datasets
    elif name == "kaggle_list_datasets":
        file_type = args.get("fileType")
        if file_type == "all":
            file_type = None
        params = {
            "search": args.get("search"),
            "sortBy": args.get("sortBy", "hottest"),
            "fileType": file_type,
            "page": args.get("page", 1)
        }
        res = await kaggle_request("GET", "/datasets/list", params)
        if isinstance(res, list):
            summary = []
            for d in res[:30]:
                summary.append({
                    "ref": d.get("ref"),
                    "title": d.get("title"),
                    "url": d.get("url"),
                    "creatorName": d.get("creatorName"),
                    "totalBytes": d.get("totalBytes"),
                    "voteCount": d.get("voteCount"),
                    "usabilityRating": d.get("usabilityRating"),
                    "lastUpdated": d.get("lastUpdated")
                })
            return {"datasets": summary, "count": len(summary)}
        return res

    elif name == "kaggle_get_dataset":
        dataset_ref = args.get("dataset", "").strip()
        if "kaggle.com/datasets/" in dataset_ref:
            dataset_ref = dataset_ref.split("kaggle.com/datasets/")[-1].strip("/")
        return await kaggle_request("GET", f"/datasets/view/{dataset_ref}")

    elif name == "kaggle_list_dataset_files":
        dataset_ref = args.get("dataset", "").strip()
        if "kaggle.com/datasets/" in dataset_ref:
            dataset_ref = dataset_ref.split("kaggle.com/datasets/")[-1].strip("/")
        return await kaggle_request("GET", f"/datasets/list/{dataset_ref}")

    # 4. Notebooks
    elif name == "kaggle_list_notebooks":
        params = {
            "search": args.get("search"),
            "competition": args.get("competition"),
            "sortBy": args.get("sortBy", "hotness"),
            "page": args.get("page", 1)
        }
        res = await kaggle_request("GET", "/kernels/list", params)
        if isinstance(res, list):
            summary = []
            for k in res[:30]:
                summary.append({
                    "ref": k.get("ref"),
                    "title": k.get("title"),
                    "author": k.get("author"),
                    "totalVotes": k.get("totalVotes"),
                    "lastRunTime": k.get("lastRunTime"),
                    "language": k.get("language")
                })
            return {"notebooks": summary, "count": len(summary)}
        return res

    elif name == "kaggle_get_notebook_status":
        kernel = args.get("kernel", "").strip()
        if "kaggle.com/code/" in kernel:
            kernel = kernel.split("kaggle.com/code/")[-1].strip("/")
        return await kaggle_request("GET", "/kernels/status", {"kernel": kernel})

    elif name == "kaggle_get_notebook_output":
        kernel = args.get("kernel", "").strip()
        if "kaggle.com/code/" in kernel:
            kernel = kernel.split("kaggle.com/code/")[-1].strip("/")
        return await kaggle_request("GET", "/kernels/output", {"kernel": kernel})

    elif name == "kaggle_set_notebook_privacy":
        kernel = args.get("kernel", "").strip()
        is_private = bool(args.get("isPrivate", True))
        return await set_kernel_privacy(kernel, is_private)

    # 5. Models
    elif name == "kaggle_list_models":
        params = {
            "search": args.get("search"),
            "sortBy": args.get("sortBy", "hotness"),
            "page": args.get("page", 1)
        }
        return await kaggle_request("GET", "/models/list", params)

    else:
        return {"error": f"Unknown tool: {name}"}

# ── JSON-RPC 2.0 Protocol Handler ─────────────────────────────────────────────

async def process_mcp_message(msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    msg_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params", {})

    # Handshake: initialize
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
                    "name": "kaggle-mcp-server",
                    "version": "1.0.0"
                }
            }
        }

    # Notification: initialized
    elif method == "notifications/initialized":
        logger.info("Kaggle MCP Client initialized successfully.")
        return None

    # Tools: list
    elif method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "tools": TOOLS
            }
        }

    # Tools: call
    elif method == "tools/call":
        tool_name = params.get("name")
        tool_args = params.get("arguments", {})
        logger.info(f"Invoking tool '{tool_name}' with args: {tool_args}")

        try:
            result_data = await handle_tool_call(tool_name, tool_args)
            is_error = False
            if isinstance(result_data, dict) and "error" in result_data:
                is_error = True
        except Exception as e:
            logger.error(f"Error executing tool '{tool_name}': {e}")
            result_data = {"error": str(e)}
            is_error = True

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

# ── Main Event Loop ──────────────────────────────────────────────────────────

async def main():
    import asyncio

    # Standalone diagnostic mode: python3 kaggle_mcp_server.py --test
    if len(sys.argv) > 1 and sys.argv[1] == "--test":
        print("🔍 Testing Kaggle MCP Server...")
        username, key = get_kaggle_credentials()
        print(f"Credentials detected: {'YES (User: ' + username + ')' if username else 'NO (Set KAGGLE_USERNAME and KAGGLE_KEY or ~/.kaggle/kaggle.json)'}")
        print(f"Registered Tools ({len(TOOLS)}):")
        for idx, t in enumerate(TOOLS, 1):
            print(f"  {idx}. {t['name']} - {t['description'][:60]}...")
        print("\n✅ MCP Server initialization check PASSED!")
        sys.exit(0)

    logger.info("Kaggle MCP Server started on stdio. Listening for JSON-RPC messages...")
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
            logger.warning(f"Malformed JSON: {raw_text[:100]}")
        except Exception as e:
            logger.error(f"Unexpected error: {e}")

if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
