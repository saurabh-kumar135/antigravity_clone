#!/usr/bin/env python3
"""
Render Model Context Protocol (MCP) Server
------------------------------------------
A standards-compliant Model Context Protocol (MCP) server that exposes Render
cloud platform capabilities (Services, Deploys, Environment Variables, Custom Domains,
PostgreSQL, Redis, Jobs) to any MCP-enabled AI client over stdio JSON-RPC 2.0.

Authentication:
  Reads credentials from either:
  1. Environment variable: RENDER_API_KEY
  2. Local file: ~/.render/render.json ({"api_key": "rnd_..."}) or ~/.render/credentials.json
"""

import sys
import os
import json
import logging
import asyncio
from typing import Any, Dict, List, Optional
import httpx

# Configure logging to stderr so stdout remains clean for JSON-RPC 2.0 protocol
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    stream=sys.stderr
)
logger = logging.getLogger("render-mcp-server")

RENDER_API_BASE = "https://api.render.com/v1"

# -- Credential Resolution ---------------------------------------------------

def get_render_api_key() -> Optional[str]:
    """Resolve Render API token from environment variables or local config."""
    key = os.getenv("RENDER_API_KEY")
    if key and key.strip():
        return key.strip()

    # Fallback to local credential files and .env files
    potential_paths = [
        os.path.expanduser("~/.render/render.json"),
        os.path.expanduser("~/.render/credentials.json"),
        os.path.expanduser("~/.config/render/credentials.json"),
        "/home/saurabh-kumar123/Desktop/Desktop/express/.env",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    ]
    for path in potential_paths:
        if os.path.exists(path):
            try:
                if path.endswith(".json"):
                    with open(path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        token = data.get("api_key") or data.get("token") or data.get("apiKey")
                        if token and str(token).strip():
                            return str(token).strip()
                elif path.endswith(".env"):
                    with open(path, "r", encoding="utf-8") as f:
                        for line in f:
                            clean_line = line.strip()
                            if clean_line.startswith("RENDER_API_KEY="):
                                token = clean_line.split("RENDER_API_KEY=", 1)[1].strip().strip('"').strip("'")
                                if token:
                                    return token
            except Exception as e:
                logger.warning("Failed to parse %s: %s", path, e)

    return None

def get_headers() -> Dict[str, str]:
    api_key = get_render_api_key()
    if not api_key:
        raise ValueError(
            "Render API Key not configured. Please set RENDER_API_KEY environment variable, "
            "or place your token in ~/.render/render.json as {\"api_key\": \"rnd_...\"}. "
            "You can generate an API key in Account Settings -> API Keys in the Render Dashboard."
        )
    return {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "Render-MCP-Server/1.0"
    }

# -- Render HTTP Client ------------------------------------------------------

async def render_request(
    method: str,
    endpoint: str,
    params: Optional[Dict[str, Any]] = None,
    json_body: Optional[Any] = None
) -> Any:
    """Execute an HTTP request against the Render REST API."""
    try:
        headers = get_headers()
    except ValueError as auth_err:
        return {"error": str(auth_err)}

    url = f"{RENDER_API_BASE}{endpoint}"
    clean_params = {k: v for k, v in (params or {}).items() if v is not None}

    async with httpx.AsyncClient(timeout=45.0, follow_redirects=True) as client:
        try:
            response = await client.request(
                method=method,
                url=url,
                headers=headers,
                params=clean_params,
                json=json_body
            )

            if response.status_code == 401:
                return {
                    "error": "Authentication failed (HTTP 401). Verify your RENDER_API_KEY is active and valid."
                }
            if response.status_code == 403:
                return {
                    "error": "Access forbidden (HTTP 403). The API token does not have permission for this resource."
                }
            if response.status_code == 404:
                return {
                    "error": f"Resource not found at {endpoint} (HTTP 404)."
                }
            if response.status_code == 204:
                return {"success": True, "message": "Operation completed successfully (No Content)."}

            # Try parsing JSON
            try:
                data = response.json()
            except Exception:
                data = {"raw_response": response.text, "status_code": response.status_code}

            if response.status_code >= 400:
                return {
                    "error": f"Render API error (HTTP {response.status_code})",
                    "details": data
                }

            return data

        except httpx.ConnectError:
            return {"error": "Failed to connect to Render API. Check your internet connection."}
        except httpx.TimeoutException:
            return {"error": "Request to Render API timed out after 45 seconds."}
        except Exception as e:
            return {"error": f"Unexpected request failure: {str(e)}"}

# -- Tools Schema Definition -------------------------------------------------

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "render_check_auth",
        "description": "Verify Render API credentials and retrieve authenticated owner and workspace information.",
        "inputSchema": {
            "type": "object",
            "properties": {}
        }
    },
    {
        "name": "render_list_owners",
        "description": "List all owners and team workspaces accessible by the authenticated Render account.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of owners to return (default 20)."
                }
            }
        }
    },
    {
        "name": "render_list_services",
        "description": "List Render services (web services, static sites, background workers, cron jobs) with status, environment, repo, and endpoints.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "type": {
                    "type": "string",
                    "description": "Filter by service type: 'web_service', 'static_site', 'background_worker', 'cron_job', or 'private_service'."
                },
                "env": {
                    "type": "string",
                    "description": "Filter by runtime environment: 'node', 'python', 'docker', 'go', 'rust', 'ruby', 'static', etc."
                },
                "name": {
                    "type": "string",
                    "description": "Filter services by name substring."
                },
                "limit": {
                    "type": "integer",
                    "description": "Limit results count (1 to 100, default 20)."
                }
            }
        }
    },
    {
        "name": "render_get_service",
        "description": "Get detailed configuration and status for a specific Render service by serviceId (e.g. srv-xxx).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "serviceId": {
                    "type": "string",
                    "description": "The unique Render Service ID (e.g., 'srv-cu9abc123')."
                }
            },
            "required": ["serviceId"]
        }
    },
    {
        "name": "render_restart_service",
        "description": "Restart the running instances of a Render service without triggering a full rebuild.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "serviceId": {
                    "type": "string",
                    "description": "The Service ID to restart."
                }
            },
            "required": ["serviceId"]
        }
    },
    {
        "name": "render_suspend_service",
        "description": "Suspend a Render service to stop compute charges and temporarily bring instances down.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "serviceId": {
                    "type": "string",
                    "description": "The Service ID to suspend."
                }
            },
            "required": ["serviceId"]
        }
    },
    {
        "name": "render_resume_service",
        "description": "Resume a suspended Render service and bring its compute instances back online.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "serviceId": {
                    "type": "string",
                    "description": "The Service ID to resume."
                }
            },
            "required": ["serviceId"]
        }
    },
    {
        "name": "render_trigger_deploy",
        "description": "Trigger a new deployment for a Render service, optionally clearing the build cache.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "serviceId": {
                    "type": "string",
                    "description": "The Service ID to deploy."
                },
                "clearCache": {
                    "type": "boolean",
                    "description": "Set to true to clear build cache before building (equivalent to 'Clear build cache & deploy')."
                }
            },
            "required": ["serviceId"]
        }
    },
    {
        "name": "render_list_deploys",
        "description": "List recent deployments for a Render service, including build status, commit hash, author, and timestamp.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "serviceId": {
                    "type": "string",
                    "description": "The Service ID."
                },
                "limit": {
                    "type": "integer",
                    "description": "Max number of deploys to return (default 10)."
                }
            },
            "required": ["serviceId"]
        }
    },
    {
        "name": "render_get_deploy",
        "description": "Get detailed deployment status, timings, and commit info for a specific deployId.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "serviceId": {
                    "type": "string",
                    "description": "The Service ID."
                },
                "deployId": {
                    "type": "string",
                    "description": "The Deploy ID (e.g., 'dep-cu9abc123')."
                }
            },
            "required": ["serviceId", "deployId"]
        }
    },
    {
        "name": "render_cancel_deploy",
        "description": "Cancel a currently running or pending deployment on Render.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "serviceId": {
                    "type": "string",
                    "description": "The Service ID."
                },
                "deployId": {
                    "type": "string",
                    "description": "The Deploy ID to cancel."
                }
            },
            "required": ["serviceId", "deployId"]
        }
    },
    {
        "name": "render_list_env_vars",
        "description": "List all environment variables configured for a specific Render service.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "serviceId": {
                    "type": "string",
                    "description": "The Service ID."
                }
            },
            "required": ["serviceId"]
        }
    },
    {
        "name": "render_update_env_vars",
        "description": "Bulk set or update environment variables for a Render service. Note: Render replaces the env var list with the provided array.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "serviceId": {
                    "type": "string",
                    "description": "The Service ID."
                },
                "envVars": {
                    "type": "array",
                    "description": "Array of {key: string, value: string} pairs to set on the service.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "key": {"type": "string"},
                            "value": {"type": "string"}
                        },
                        "required": ["key", "value"]
                    }
                }
            },
            "required": ["serviceId", "envVars"]
        }
    },
    {
        "name": "render_list_custom_domains",
        "description": "List custom domains attached to a service along with verification and SSL certificate status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "serviceId": {
                    "type": "string",
                    "description": "The Service ID."
                }
            },
            "required": ["serviceId"]
        }
    },
    {
        "name": "render_verify_custom_domain",
        "description": "Trigger verification of DNS and SSL certificates for a custom domain on Render.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "serviceId": {
                    "type": "string",
                    "description": "The Service ID."
                },
                "customDomainId": {
                    "type": "string",
                    "description": "The Custom Domain ID or domain name."
                }
            },
            "required": ["serviceId", "customDomainId"]
        }
    },
    {
        "name": "render_list_jobs",
        "description": "List one-off jobs and task executions for a service (e.g. database migrations or maintenance tasks).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "serviceId": {
                    "type": "string",
                    "description": "The Service ID."
                },
                "limit": {
                    "type": "integer",
                    "description": "Max number of jobs to return (default 10)."
                }
            },
            "required": ["serviceId"]
        }
    },
    {
        "name": "render_create_job",
        "description": "Run a one-off execution job with a custom start command on a Render service.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "serviceId": {
                    "type": "string",
                    "description": "The Service ID to execute the job on."
                },
                "startCommand": {
                    "type": "string",
                    "description": "The command line string to run (e.g., 'python manage.py migrate')."
                }
            },
            "required": ["serviceId", "startCommand"]
        }
    },
    {
        "name": "render_list_postgres",
        "description": "List all managed PostgreSQL databases in the Render account.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "description": "Limit results (default 20)."
                }
            }
        }
    },
    {
        "name": "render_get_postgres",
        "description": "Get detailed information for a specific Render PostgreSQL database (status, plan, version, connections).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "postgresId": {
                    "type": "string",
                    "description": "The PostgreSQL Database ID (e.g. 'dpg-cu9abc123')."
                }
            },
            "required": ["postgresId"]
        }
    },
    {
        "name": "render_list_redis",
        "description": "List all managed Redis / Key-Value instances in the Render account.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "description": "Limit results (default 20)."
                }
            }
        }
    }
]

# -- Tool Execution Handlers -------------------------------------------------

async def handle_tool_call(name: str, args: Dict[str, Any]) -> Any:
    """Route tool invocations to their corresponding Render REST API handlers."""

    if name == "render_check_auth":
        owners_result = await render_request("GET", "/owners", params={"limit": 5})
        if isinstance(owners_result, dict) and "error" in owners_result:
            return {
                "status": "error",
                "authenticated": False,
                "message": owners_result["error"]
            }
        return {
            "status": "success",
            "authenticated": True,
            "message": "Render API credentials are valid and active.",
            "workspaces": owners_result
        }

    elif name == "render_list_owners":
        limit = args.get("limit", 20)
        return await render_request("GET", "/owners", params={"limit": limit})

    elif name == "render_list_services":
        params: Dict[str, Any] = {}
        if "type" in args:
            params["type"] = args["type"]
        if "env" in args:
            params["env"] = args["env"]
        if "name" in args:
            params["name"] = args["name"]
        if "limit" in args:
            params["limit"] = args["limit"]
        else:
            params["limit"] = 20
        return await render_request("GET", "/services", params=params)

    elif name == "render_get_service":
        service_id = args["serviceId"].strip()
        return await render_request("GET", f"/services/{service_id}")

    elif name == "render_restart_service":
        service_id = args["serviceId"].strip()
        res = await render_request("POST", f"/services/{service_id}/restart")
        return res if res else {"status": "success", "message": f"Service {service_id} restart initiated."}

    elif name == "render_suspend_service":
        service_id = args["serviceId"].strip()
        res = await render_request("POST", f"/services/{service_id}/suspend")
        return res if res else {"status": "success", "message": f"Service {service_id} suspended successfully."}

    elif name == "render_resume_service":
        service_id = args["serviceId"].strip()
        res = await render_request("POST", f"/services/{service_id}/resume")
        return res if res else {"status": "success", "message": f"Service {service_id} resumed successfully."}

    elif name == "render_trigger_deploy":
        service_id = args["serviceId"].strip()
        clear_cache = args.get("clearCache", False)
        body = {
            "clearCache": "clear" if clear_cache else "do_not_clear"
        }
        return await render_request("POST", f"/services/{service_id}/deploys", json_body=body)

    elif name == "render_list_deploys":
        service_id = args["serviceId"].strip()
        limit = args.get("limit", 10)
        return await render_request("GET", f"/services/{service_id}/deploys", params={"limit": limit})

    elif name == "render_get_deploy":
        service_id = args["serviceId"].strip()
        deploy_id = args["deployId"].strip()
        return await render_request("GET", f"/services/{service_id}/deploys/{deploy_id}")

    elif name == "render_cancel_deploy":
        service_id = args["serviceId"].strip()
        deploy_id = args["deployId"].strip()
        res = await render_request("POST", f"/services/{service_id}/deploys/{deploy_id}/cancel")
        return res if res else {"status": "success", "message": f"Deploy {deploy_id} canceled successfully."}

    elif name == "render_list_env_vars":
        service_id = args["serviceId"].strip()
        return await render_request("GET", f"/services/{service_id}/env-vars")

    elif name == "render_update_env_vars":
        service_id = args["serviceId"].strip()
        env_vars = args.get("envVars", [])
        return await render_request("PUT", f"/services/{service_id}/env-vars", json_body=env_vars)

    elif name == "render_list_custom_domains":
        service_id = args["serviceId"].strip()
        return await render_request("GET", f"/services/{service_id}/custom-domains")

    elif name == "render_verify_custom_domain":
        service_id = args["serviceId"].strip()
        domain_id = args["customDomainId"].strip()
        res = await render_request("POST", f"/services/{service_id}/custom-domains/{domain_id}/verify")
        return res if res else {"status": "success", "message": f"Verification triggered for domain {domain_id}."}

    elif name == "render_list_jobs":
        service_id = args["serviceId"].strip()
        limit = args.get("limit", 10)
        return await render_request("GET", f"/services/{service_id}/jobs", params={"limit": limit})

    elif name == "render_create_job":
        service_id = args["serviceId"].strip()
        cmd = args["startCommand"].strip()
        return await render_request("POST", f"/services/{service_id}/jobs", json_body={"startCommand": cmd})

    elif name == "render_list_postgres":
        limit = args.get("limit", 20)
        return await render_request("GET", "/postgres", params={"limit": limit})

    elif name == "render_get_postgres":
        postgres_id = args["postgresId"].strip()
        return await render_request("GET", f"/postgres/{postgres_id}")

    elif name == "render_list_redis":
        limit = args.get("limit", 20)
        return await render_request("GET", "/redis", params={"limit": limit})

    else:
        raise ValueError(f"Unknown tool name: {name}")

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
                    "name": "render-mcp-server",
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
    # Diagnostic test mode: python3 render_mcp_server.py --test
    if len(sys.argv) > 1 and sys.argv[1] == "--test":
        print("Testing Render MCP Server initialization...")
        api_key = get_render_api_key()
        masked = (api_key[:6] + "..." + api_key[-4:]) if api_key else "NOT SET"
        print(f"API Key Detected: {masked}")
        print(f"Total Registered Tools: {len(TOOLS)}")
        for idx, t in enumerate(TOOLS, 1):
            print(f"  {idx}. {t['name']} - {t['description'][:65]}...")
        print("\nRender MCP Server initialization check PASSED!")
        sys.exit(0)

    logger.info("Render MCP Server running on stdio JSON-RPC 2.0. Waiting for client messages...")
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
