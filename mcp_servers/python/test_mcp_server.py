#!/usr/bin/env python3
"""
Test script for Local Files MCP Server
This demonstrates how to interact with the MCP server
"""

import subprocess
import json

def test_mcp_server(method, params):
    """Send a request to the MCP server and get response"""
    request = json.dumps({"method": method, "params": params})
    
    result = subprocess.run(
        ["python3", "local_files_mcp_server.py"],
        input=request,
        capture_output=True,
        text=True,
        cwd="/home/saurabh-kumar123/Desktop/Desktop/express"
    )
    
    # Parse response
    try:
        response = json.loads(result.stdout.strip().split('\n')[-1])
        return response
    except:
        return {"error": "Failed to parse response", "output": result.stdout, "stderr": result.stderr}

# Test 1: List directory
print("=" * 60)
print("TEST 1: List current directory")
print("=" * 60)
response = test_mcp_server("list_directory", {"path": "."})
if response.get("success"):
    items = response.get("items", [])
    print(f"Found {len(items)} items:")
    for item in items[:10]:  # Show first 10
        print(f"  - {item['name']} ({item['type']})")
    print(f"  ... and {len(items) - 10} more items\n")
else:
    print(f"Error: {response.get('error')}\n")

# Test 2: Read a file
print("=" * 60)
print("TEST 2: Read a.py file")
print("=" * 60)
response = test_mcp_server("read_file", {"filepath": "a.py"})
if response.get("success"):
    content = response.get("content", "")
    print(f"File content ({len(content)} characters):")
    print(content[:200] + "..." if len(content) > 200 else content)
    print()
else:
    print(f"Error: {response.get('error')}\n")

# Test 3: Search for Python files
print("=" * 60)
print("TEST 3: Search for .py files")
print("=" * 60)
response = test_mcp_server("search_files", {"pattern": ".py", "directory": "."})
if response.get("success"):
    matches = response.get("matches", [])
    print(f"Found {len(matches)} Python files:")
    for match in matches[:10]:  # Show first 10
        print(f"  - {match}")
    if len(matches) > 10:
        print(f"  ... and {len(matches) - 10} more files")
    print()
else:
    print(f"Error: {response.get('error')}\n")

# Test 4: Get file info
print("=" * 60)
print("TEST 4: Get info for a.py")
print("=" * 60)
response = test_mcp_server("get_file_info", {"filepath": "a.py"})
if response.get("success"):
    info = response.get("info", {})
    print(f"File: {info.get('path')}")
    print(f"Size: {info.get('size')} bytes")
    print(f"Is file: {info.get('is_file')}")
    print(f"Is directory: {info.get('is_directory')}")
    print()
else:
    print(f"Error: {response.get('error')}\n")

print("=" * 60)
print("All tests completed!")
print("=" * 60)
