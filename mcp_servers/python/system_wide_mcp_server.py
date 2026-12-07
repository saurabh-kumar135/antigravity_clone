#!/usr/bin/env python3
"""
System-Wide MCP Server for Local File System Operations
This provides access to ALL files on your computer, excluding personal directories
"""

import os
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

class SystemWideMCPServer:
    """MCP Server with system-wide file access and privacy filters"""
    
    def __init__(self):
        # Start from root directory for full system access
        self.base_path = "/"
        
        # Directories to EXCLUDE (personal/sensitive files)
        self.excluded_dirs = {
            # Personal directories
            os.path.expanduser("~/Documents/Personal"),
            os.path.expanduser("~/Documents/Private"),
            os.path.expanduser("~/Private"),
            os.path.expanduser("~/.ssh"),  # SSH keys
            os.path.expanduser("~/.gnupg"),  # GPG keys
            
            # Browser data (contains passwords, history)
            os.path.expanduser("~/.config/google-chrome"),
            os.path.expanduser("~/.mozilla"),
            os.path.expanduser("~/.config/chromium"),
            
            # Sensitive system directories
            "/root",  # Root user home
            "/proc",  # Process info
            "/sys",   # System info
            
            # Add more personal directories here as needed
            # Example: os.path.expanduser("~/Photos/Family"),
        }
        
        # File patterns to exclude
        self.excluded_patterns = {
            ".password",
            ".secret",
            "id_rsa",  # SSH private keys
            "id_dsa",
            "id_ecdsa",
            "id_ed25519",
        }
    
    def is_path_allowed(self, path: str) -> bool:
        """Check if a path is allowed (not in excluded directories)"""
        abs_path = os.path.abspath(path)
        
        # Check if path is in excluded directories
        for excluded in self.excluded_dirs:
            if abs_path.startswith(os.path.abspath(excluded)):
                return False
        
        # Check if filename matches excluded patterns
        filename = os.path.basename(abs_path)
        for pattern in self.excluded_patterns:
            if pattern in filename.lower():
                return False
        
        return True
    
    def list_directory(self, path: str = ".") -> Dict[str, Any]:
        """List all files and directories in a given path"""
        full_path = os.path.abspath(path)
        
        if not self.is_path_allowed(full_path):
            return {"success": False, "error": "Access denied: Path is in excluded directories"}
        
        try:
            items = []
            for item in os.listdir(full_path):
                item_path = os.path.join(full_path, item)
                
                # Skip excluded items
                if not self.is_path_allowed(item_path):
                    continue
                
                try:
                    items.append({
                        "name": item,
                        "type": "directory" if os.path.isdir(item_path) else "file",
                        "size": os.path.getsize(item_path) if os.path.isfile(item_path) else None,
                        "modified": os.path.getmtime(item_path),
                        "path": item_path
                    })
                except (PermissionError, OSError):
                    # Skip items we can't access
                    continue
                    
            return {"success": True, "items": items, "path": full_path}
        except PermissionError:
            return {"success": False, "error": f"Permission denied: {full_path}"}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def read_file(self, filepath: str) -> Dict[str, Any]:
        """Read content of a file"""
        full_path = os.path.abspath(filepath)
        
        if not self.is_path_allowed(full_path):
            return {"success": False, "error": "Access denied: File is in excluded directories"}
        
        try:
            with open(full_path, 'r', encoding='utf-8') as f:
                content = f.read()
            return {"success": True, "content": content, "path": full_path}
        except PermissionError:
            return {"success": False, "error": f"Permission denied: {full_path}"}
        except UnicodeDecodeError:
            return {"success": False, "error": "File is binary or not UTF-8 encoded"}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def write_file(self, filepath: str, content: str) -> Dict[str, Any]:
        """Write content to a file"""
        full_path = os.path.abspath(filepath)
        
        if not self.is_path_allowed(full_path):
            return {"success": False, "error": "Access denied: File is in excluded directories"}
        
        try:
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            with open(full_path, 'w', encoding='utf-8') as f:
                f.write(content)
            return {"success": True, "message": f"File written: {full_path}"}
        except PermissionError:
            return {"success": False, "error": f"Permission denied: {full_path}"}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def search_files(self, pattern: str, directory: str = None, max_results: int = 100) -> Dict[str, Any]:
        """Search for files matching a pattern across the entire system"""
        if directory is None:
            # Search from home directory by default for safety
            directory = os.path.expanduser("~")
        
        full_path = os.path.abspath(directory)
        
        if not self.is_path_allowed(full_path):
            return {"success": False, "error": "Access denied: Directory is in excluded directories"}
        
        try:
            matches = []
            for root, dirs, files in os.walk(full_path):
                # Filter out excluded directories
                dirs[:] = [d for d in dirs if self.is_path_allowed(os.path.join(root, d))]
                
                for file in files:
                    if len(matches) >= max_results:
                        break
                    
                    if pattern.lower() in file.lower():
                        file_path = os.path.join(root, file)
                        if self.is_path_allowed(file_path):
                            matches.append(file_path)
                
                if len(matches) >= max_results:
                    break
                    
            return {"success": True, "matches": matches, "count": len(matches)}
        except PermissionError:
            return {"success": False, "error": f"Permission denied: {full_path}"}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def get_file_info(self, filepath: str) -> Dict[str, Any]:
        """Get detailed information about a file"""
        full_path = os.path.abspath(filepath)
        
        if not self.is_path_allowed(full_path):
            return {"success": False, "error": "Access denied: File is in excluded directories"}
        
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
                    "is_directory": os.path.isdir(full_path),
                    "permissions": oct(stat.st_mode)[-3:]
                }
            }
        except PermissionError:
            return {"success": False, "error": f"Permission denied: {full_path}"}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def list_excluded_dirs(self) -> Dict[str, Any]:
        """List all excluded directories for transparency"""
        return {
            "success": True,
            "excluded_directories": list(self.excluded_dirs),
            "excluded_patterns": list(self.excluded_patterns)
        }
    
    def handle_request(self, request: Dict[str, Any]) -> Dict[str, Any]:
        """Handle incoming MCP requests"""
        method = request.get("method")
        params = request.get("params", {})
        
        if method == "list_directory":
            return self.list_directory(params.get("path", os.path.expanduser("~")))
        elif method == "read_file":
            return self.read_file(params.get("filepath"))
        elif method == "write_file":
            return self.write_file(params.get("filepath"), params.get("content"))
        elif method == "search_files":
            return self.search_files(
                params.get("pattern"),
                params.get("directory"),
                params.get("max_results", 100)
            )
        elif method == "get_file_info":
            return self.get_file_info(params.get("filepath"))
        elif method == "list_excluded_dirs":
            return self.list_excluded_dirs()
        else:
            return {"success": False, "error": f"Unknown method: {method}"}

def main():
    """Main entry point for the MCP server"""
    server = SystemWideMCPServer()
    
    print(f"System-Wide MCP Server started with privacy filters", file=sys.stderr)
    print(f"Excluded directories: {len(server.excluded_dirs)}", file=sys.stderr)
    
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
