#!/usr/bin/env python3
"""
LinkedIn MCP Server
Provides LinkedIn automation capabilities through MCP protocol
"""

import os
import json
import sys
import subprocess
from typing import Any, Dict, List, Optional

class LinkedInMCPServer:
    """MCP Server for LinkedIn automation"""
    
    def __init__(self):
        self.base_path = "/home/saurabh-kumar123/Desktop/Desktop/express/AutoApply"
        self.scraper_path = os.path.join(self.base_path, "services/scrapers/linkedinScraper.js")
        
    def search_jobs(self, keywords: str, location: str = "India", limit: int = 20) -> Dict[str, Any]:
        """
        Search for jobs on LinkedIn
        
        Args:
            keywords: Job search keywords (e.g., "Software Engineer", "AI ML")
            location: Job location (default: "India")
            limit: Maximum number of jobs to return (default: 20)
        
        Returns:
            Dictionary with job listings
        """
        try:
            # Create a temporary Node.js script to call the LinkedIn scraper
            script = f"""
const {{ scrapeLinkedInJobs }} = require('{self.scraper_path}');

(async () => {{
    try {{
        const jobs = await scrapeLinkedInJobs('{keywords}', '{location}');
        console.log(JSON.stringify({{ success: true, jobs: jobs.slice(0, {limit}) }}));
    }} catch (error) {{
        console.log(JSON.stringify({{ success: false, error: error.message }}));
    }}
}})();
"""
            
            # Write temporary script
            temp_script = os.path.join(self.base_path, 'temp_linkedin_search.js')
            with open(temp_script, 'w') as f:
                f.write(script)
            
            # Run the script
            result = subprocess.run(
                ['node', temp_script],
                cwd=self.base_path,
                capture_output=True,
                text=True,
                timeout=180  # 3 minutes timeout
            )
            
            # Clean up
            if os.path.exists(temp_script):
                os.remove(temp_script)
            
            if result.returncode == 0:
                try:
                    output = json.loads(result.stdout.strip().split('\n')[-1])
                    return output
                except json.JSONDecodeError:
                    return {
                        "success": False,
                        "error": "Failed to parse LinkedIn scraper output",
                        "raw_output": result.stdout
                    }
            else:
                return {
                    "success": False,
                    "error": f"LinkedIn scraper failed: {result.stderr}"
                }
                
        except subprocess.TimeoutExpired:
            return {"success": False, "error": "LinkedIn search timed out (3 minutes)"}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def get_profile_info(self, profile_url: str) -> Dict[str, Any]:
        """
        Get LinkedIn profile information
        
        Args:
            profile_url: LinkedIn profile URL
        
        Returns:
            Dictionary with profile information
        """
        try:
            script = f"""
const {{ getLinkedInProfile }} = require('./services/scrapers/linkedinAdvanced.js');

(async () => {{
    try {{
        const profile = await getLinkedInProfile('{profile_url}');
        console.log(JSON.stringify({{ success: true, profile: profile }}));
    }} catch (error) {{
        console.log(JSON.stringify({{ success: false, error: error.message }}));
    }}
}})();
"""
            
            temp_script = os.path.join(self.base_path, 'temp_linkedin_profile.js')
            with open(temp_script, 'w') as f:
                f.write(script)
            
            result = subprocess.run(
                ['node', temp_script],
                cwd=self.base_path,
                capture_output=True,
                text=True,
                timeout=120
            )
            
            if os.path.exists(temp_script):
                os.remove(temp_script)
            
            if result.returncode == 0:
                try:
                    output = json.loads(result.stdout.strip().split('\n')[-1])
                    return output
                except json.JSONDecodeError:
                    return {"success": False, "error": "Failed to parse profile data"}
            else:
                return {"success": False, "error": f"Profile scraping failed: {result.stderr}"}
                
        except subprocess.TimeoutExpired:
            return {"success": False, "error": "Profile scraping timed out"}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def apply_to_job(self, job_url: str, resume_path: str = None) -> Dict[str, Any]:
        """
        Apply to a LinkedIn job
        
        Args:
            job_url: LinkedIn job posting URL
            resume_path: Path to resume file (optional)
        
        Returns:
            Dictionary with application status
        """
        try:
            script = f"""
const {{ applyToLinkedInJob }} = require('./services/scrapers/linkedinAdvanced.js');

(async () => {{
    try {{
        const result = await applyToLinkedInJob('{job_url}', {f"'{resume_path}'" if resume_path else 'null'});
        console.log(JSON.stringify(result));
    }} catch (error) {{
        console.log(JSON.stringify({{ success: false, error: error.message }}));
    }}
}})();
"""
            
            temp_script = os.path.join(self.base_path, 'temp_linkedin_apply.js')
            with open(temp_script, 'w') as f:
                f.write(script)
            
            result = subprocess.run(
                ['node', temp_script],
                cwd=self.base_path,
                capture_output=True,
                text=True,
                timeout=300  # 5 minutes for application process
            )
            
            if os.path.exists(temp_script):
                os.remove(temp_script)
            
            if result.returncode == 0:
                try:
                    output = json.loads(result.stdout.strip().split('\n')[-1])
                    return output
                except json.JSONDecodeError:
                    return {"success": False, "error": "Failed to parse application result"}
            else:
                return {"success": False, "error": f"Job application failed: {result.stderr}"}
                
        except subprocess.TimeoutExpired:
            return {"success": False, "error": "Job application timed out (5 minutes)"}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def send_connection_request(self, profile_url: str, message: str = "") -> Dict[str, Any]:
        """
        Send a connection request on LinkedIn
        
        Args:
            profile_url: LinkedIn profile URL
            message: Optional connection message
        
        Returns:
            Dictionary with request status
        """
        try:
            # Escape message for JavaScript
            escaped_message = message.replace("'", "\\'").replace('"', '\\"').replace('\n', '\\n')
            
            script = f"""
const {{ sendConnectionRequest }} = require('./services/scrapers/linkedinAdvanced.js');

(async () => {{
    try {{
        const result = await sendConnectionRequest('{profile_url}', '{escaped_message}');
        console.log(JSON.stringify(result));
    }} catch (error) {{
        console.log(JSON.stringify({{ success: false, error: error.message }}));
    }}
}})();
"""
            
            temp_script = os.path.join(self.base_path, 'temp_linkedin_connect.js')
            with open(temp_script, 'w') as f:
                f.write(script)
            
            result = subprocess.run(
                ['node', temp_script],
                cwd=self.base_path,
                capture_output=True,
                text=True,
                timeout=120
            )
            
            if os.path.exists(temp_script):
                os.remove(temp_script)
            
            if result.returncode == 0:
                try:
                    output = json.loads(result.stdout.strip().split('\n')[-1])
                    return output
                except json.JSONDecodeError:
                    return {"success": False, "error": "Failed to parse connection result"}
            else:
                return {"success": False, "error": f"Connection request failed: {result.stderr}"}
                
        except subprocess.TimeoutExpired:
            return {"success": False, "error": "Connection request timed out"}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    def get_job_recommendations(self, preferences: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get job recommendations based on preferences
        
        Args:
            preferences: Dictionary with job preferences (keywords, location, experience, etc.)
        
        Returns:
            Dictionary with recommended jobs
        """
        # Use the search functionality with preferences
        keywords = preferences.get("keywords", "")
        location = preferences.get("location", "India")
        
        if not keywords:
            return {"success": False, "error": "Keywords are required for job recommendations"}
        
        return self.search_jobs(keywords, location)
    
    def list_available_methods(self) -> Dict[str, Any]:
        """List all available LinkedIn MCP methods"""
        return {
            "success": True,
            "methods": [
                {
                    "name": "search_jobs",
                    "description": "Search for jobs on LinkedIn",
                    "params": ["keywords", "location", "limit"],
                    "status": "implemented"
                },
                {
                    "name": "get_profile_info",
                    "description": "Get LinkedIn profile information",
                    "params": ["profile_url"],
                    "status": "implemented"
                },
                {
                    "name": "apply_to_job",
                    "description": "Apply to a LinkedIn job (Easy Apply only)",
                    "params": ["job_url", "resume_path"],
                    "status": "implemented"
                },
                {
                    "name": "send_connection_request",
                    "description": "Send a connection request",
                    "params": ["profile_url", "message"],
                    "status": "implemented"
                },
                {
                    "name": "get_job_recommendations",
                    "description": "Get job recommendations based on preferences",
                    "params": ["preferences"],
                    "status": "implemented"
                }
            ]
        }
    
    def handle_request(self, request: Dict[str, Any]) -> Dict[str, Any]:
        """Handle incoming MCP requests"""
        method = request.get("method")
        params = request.get("params", {})
        
        if method == "search_jobs":
            return self.search_jobs(
                params.get("keywords", ""),
                params.get("location", "India"),
                params.get("limit", 20)
            )
        elif method == "get_profile_info":
            return self.get_profile_info(params.get("profile_url"))
        elif method == "apply_to_job":
            return self.apply_to_job(
                params.get("job_url"),
                params.get("resume_path")
            )
        elif method == "send_connection_request":
            return self.send_connection_request(
                params.get("profile_url"),
                params.get("message", "")
            )
        elif method == "get_job_recommendations":
            return self.get_job_recommendations(params.get("preferences", {}))
        elif method == "list_methods":
            return self.list_available_methods()
        else:
            return {"success": False, "error": f"Unknown method: {method}"}

def main():
    """Main entry point for the MCP server"""
    server = LinkedInMCPServer()
    
    print(f"LinkedIn MCP Server started", file=sys.stderr)
    print(f"Base path: {server.base_path}", file=sys.stderr)
    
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
        except Exception as e:
            print(json.dumps({"success": False, "error": str(e)}))
            sys.stdout.flush()

if __name__ == "__main__":
    main()
