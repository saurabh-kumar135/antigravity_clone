#!/usr/bin/env python3
"""
Custom MCP Server for Local File System Operations
This provides enhanced file system access through MCP protocol
"""

import os
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

class LocalFilesMCPServer:
    """MCP Server for local file system operations"""
    
    def __init__(self, base_path: str = None):
        self.base_path = base_path or os.getcwd()
        
    def list_directory(self, path: str = ".") -> Dict[str, Any]:
        """List all files and directories in a given path"""
        full_path = os.path.join(self.base_path, path)
        try:
            items = []
            for item in os.listdir(full_path):
                item_path = os.path.join(full_path, item)
                items.append({
                    "name": item,
                    "type": "directory" if os.path.isdir(item_path) else "file",
                    "size": os.path.getsize(item_path) if os.path.isfile(item_path) else None,
                    "modified": os.path.getmtime(item_path)
                })
            return {"success": True, "items": items}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def read_file(self, filepath: str) -> Dict[str, Any]:
        """Read content of a file"""
        full_path = os.path.join(self.base_path, filepath)
        try:
            with open(full_path, 'r', encoding='utf-8') as f:
                content = f.read()
            return {"success": True, "content": content}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def write_file(self, filepath: str, content: str) -> Dict[str, Any]:
        """Write content to a file"""
        full_path = os.path.join(self.base_path, filepath)
        try:
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            with open(full_path, 'w', encoding='utf-8') as f:
                f.write(content)
            return {"success": True, "message": f"File written: {filepath}"}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def search_files(self, pattern: str, directory: str = ".") -> Dict[str, Any]:
        """Search for files matching a pattern"""
        full_path = os.path.join(self.base_path, directory)
        try:
            matches = []
            for root, dirs, files in os.walk(full_path):
                for file in files:
                    if pattern.lower() in file.lower():
                        matches.append(os.path.join(root, file))
            return {"success": True, "matches": matches}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def get_file_info(self, filepath: str) -> Dict[str, Any]:
        """Get detailed information about a file"""
        full_path = os.path.join(self.base_path, filepath)
        try:
            stat = os.stat(full_path)
            return {
                "success": True,
                "info": {
                    "path": full_path,
                    "size": stat.st_size,
                    "created": stat.st_ctime,
                    "modified": stat.st_mtime,
                    "is_file": os.path.isfile(full_path),
                    "is_directory": os.path.isdir(full_path)
                }
            }
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def handle_request(self, request: Dict[str, Any]) -> Dict[str, Any]:
        """Handle incoming MCP requests"""
        method = request.get("method")
        params = request.get("params", {})
        
        if method == "list_directory":
            return self.list_directory(params.get("path", "."))
        elif method == "read_file":
            return self.read_file(params.get("filepath"))
        elif method == "write_file":
            return self.write_file(params.get("filepath"), params.get("content"))
        elif method == "search_files":
            return self.search_files(params.get("pattern"), params.get("directory", "."))
        elif method == "get_file_info":
            return self.get_file_info(params.get("filepath"))
        else:
            return {"success": False, "error": f"Unknown method: {method}"}

def main():
    """Main entry point for the MCP server"""
    # Set base path (you can customize this)
    base_path = "/home/saurabh-kumar123/Desktop/Desktop/express"
    server = LocalFilesMCPServer(base_path)
    
    print(f"Local Files MCP Server started. Base path: {base_path}", file=sys.stderr)
    
    # Simple stdio-based MCP protocol
    for line in sys.stdin:
        try:
            request = json.loads(line)
            response = server.handle_request(request)
            print(json.dumps(response))
            sys.stdout.flush()
        except json.JSONDecodeError:
            print(json.dumps({"success": False, "error": "Invalid JSON"}))
            sys.stdout.flush()

if __name__ == "__main__":
    main()
