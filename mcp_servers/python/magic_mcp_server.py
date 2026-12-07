#!/usr/bin/env python3
"""
Magic VLSI MCP Server
======================
Model Context Protocol (MCP) server for Magic VLSI Layout Tool.
Provides AI agents with tools for layout inspection, DRC checks,
SPICE extraction, and GDS/MAG conversions.
"""
import os
import subprocess
from typing import Optional
from mcp.server.fastmcp import FastMCP

# Initialize FastMCP server
mcp = FastMCP("magic-vlsi-server")

def _execute_magic_tcl(tcl_commands: str, tech_file: Optional[str] = None, working_dir: Optional[str] = None) -> str:
    """Executes Tcl commands in a headless, non-interactive Magic session."""
    cmd = ["magic", "-dnull", "-noconsole"]
    if tech_file:
        cmd.extend(["-T", tech_file])
    full_script = f"{tcl_commands}\nquit -noprompt\n"
    try:
        result = subprocess.run(
            cmd,
            input=full_script,
            text=True,
            capture_output=True,
            cwd=working_dir or os.getcwd(),
            timeout=120
        )
        output = result.stdout.strip()
        if result.stderr:
            output += f"\n[STDERR]:\n{result.stderr.strip()}"
        return output if output else "Executed successfully with no output."
    except subprocess.TimeoutExpired:
        return "Error: Magic execution timed out (120s limit)."
    except FileNotFoundError:
        return "Error: 'magic' executable not found on PATH. Run: sudo apt install magic"
    except Exception as e:
        return f"Unexpected error: {str(e)}"

@mcp.tool()
def execute_magic_commands(commands: str, tech_file: Optional[str] = None, working_dir: Optional[str] = None) -> str:
    """
    Execute custom Tcl commands in Magic VLSI in headless mode.
    Example: "load inverter\nbox 0 0 10 10\npaint metal1\nsave"
    """
    return _execute_magic_tcl(commands, tech_file=tech_file, working_dir=working_dir)

@mcp.tool()
def run_drc_check(cell_name: str, tech_file: Optional[str] = None, working_dir: Optional[str] = None) -> str:
    """Load a cell and run Design Rule Checking (DRC) to detect violations."""
    tcl = f"""
load {cell_name}
drc on
drc check
puts "=== DRC VIOLATION COUNT ==="
puts [drc list count]
puts "=== DRC VIOLATION DETAILS ==="
puts [drc listall why]
"""
    return _execute_magic_tcl(tcl, tech_file=tech_file, working_dir=working_dir)

@mcp.tool()
def extract_spice_netlist(cell_name: str, output_spice_file: Optional[str] = None, tech_file: Optional[str] = None, working_dir: Optional[str] = None) -> str:
    """Extract a cell layout into a SPICE netlist with parasitics."""
    out_file = output_spice_file or f"{cell_name}.spice"
    tcl = f"""
load {cell_name}
extract all
ext2spice lvs
ext2spice -o {out_file}
puts "SPICE extraction complete -> {out_file}"
"""
    return _execute_magic_tcl(tcl, tech_file=tech_file, working_dir=working_dir)

@mcp.tool()
def convert_gds_to_mag(gds_file: str, tech_file: Optional[str] = None, working_dir: Optional[str] = None) -> str:
    """Convert an industry-standard GDSII file (.gds) into Magic cells (.mag)."""
    tcl = f"""
calma read {gds_file}
puts "Successfully imported GDSII: {gds_file}"
"""
    return _execute_magic_tcl(tcl, tech_file=tech_file, working_dir=working_dir)

@mcp.tool()
def export_mag_to_gds(cell_name: str, output_gds: str, tech_file: Optional[str] = None, working_dir: Optional[str] = None) -> str:
    """Export a Magic layout cell into a GDSII stream file (.gds)."""
    tcl = f"""
load {cell_name}
calma write {output_gds}
puts "Successfully exported cell {cell_name} to GDSII: {output_gds}"
"""
    return _execute_magic_tcl(tcl, tech_file=tech_file, working_dir=working_dir)

@mcp.tool()
def get_cell_info(cell_name: str, tech_file: Optional[str] = None, working_dir: Optional[str] = None) -> str:
    """Inspect cell bounding box, subcell instances, and layer contents."""
    tcl = f"""
load {cell_name}
puts "=== BOUNDING BOX ==="
puts [box values]
puts "=== SUBCELL INSTANCES ==="
puts [instance list]
puts "=== ACTIVE LAYERS ==="
puts [what]
"""
    return _execute_magic_tcl(tcl, tech_file=tech_file, working_dir=working_dir)

if __name__ == "__main__":
    mcp.run()
