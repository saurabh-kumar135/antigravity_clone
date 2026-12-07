#!/usr/bin/env python3
"""
OpenROAD MCP Server
===================
Model Context Protocol (MCP) server for OpenROAD.
Provides AI agents with tools for ASIC physical design, floorplanning,
placement, clock tree synthesis (CTS), routing, and static timing analysis (STA).
"""
import os
import subprocess
from typing import List, Optional
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("openroad-server")

def _execute_openroad(tcl_commands: str, working_dir: Optional[str] = None) -> str:
    """Executes Tcl commands in a headless OpenROAD session."""
    cmd = ["openroad", "-exit"]
    try:
        result = subprocess.run(
            cmd,
            input=tcl_commands,
            text=True,
            capture_output=True,
            cwd=working_dir or os.getcwd(),
            timeout=300
        )
        output = result.stdout.strip()
        if result.stderr:
            output += f"\n[STDERR]:\n{result.stderr.strip()}"
        return output if output else "Executed successfully with no output."
    except subprocess.TimeoutExpired:
        return "Error: OpenROAD execution timed out (300s limit)."
    except FileNotFoundError:
        return "Error: 'openroad' executable not found on PATH."
    except Exception as e:
        return f"Unexpected error: {str(e)}"

@mcp.tool()
def execute_openroad_tcl(commands: str, working_dir: Optional[str] = None) -> str:
    """
    Execute custom Tcl commands inside OpenROAD.
    Example: "read_lef tech.lef; read_def design.def; report_checks -path_delay max"
    """
    return _execute_openroad(commands, working_dir=working_dir)

@mcp.tool()
def run_sta_timing_analysis(
    netlist_file: str,
    top_module: str,
    sdc_file: str,
    liberty_files: List[str],
    spef_file: Optional[str] = None,
    working_dir: Optional[str] = None
) -> str:
    """
    Runs Static Timing Analysis (STA) on a gate-level netlist.
    Returns setup/hold slack, Worst Negative Slack (WNS), Total Negative Slack (TNS),
    and critical path delay breakdown.
    """
    libs = "\n".join([f"read_liberty {l}" for l in liberty_files])
    spef_cmd = f"read_spef {spef_file}" if spef_file else ""
    tcl = f"""
{libs}
read_verilog {netlist_file}
link_design {top_module}
read_sdc {sdc_file}
{spef_cmd}

puts "=== WORST NEGATIVE SLACK (WNS) ==="
report_wns
puts "=== TOTAL NEGATIVE SLACK (TNS) ==="
report_tns
puts "=== CRITICAL SETUP PATH (MAX) ==="
report_checks -path_delay max -format full_clock_expanded
puts "=== CRITICAL HOLD PATH (MIN) ==="
report_checks -path_delay min -format full_clock_expanded
"""
    return _execute_openroad(tcl, working_dir=working_dir)

@mcp.tool()
def inspect_def_layout(
    def_file: str,
    lef_files: List[str],
    working_dir: Optional[str] = None
) -> str:
    """
    Inspects a routed or placed DEF layout file and reports die area,
    core utilization, and cell usage.
    """
    lefs = "\n".join([f"read_lef {l}" for l in lef_files])
    tcl = f"""
{lefs}
read_def {def_file}
puts "=== DESIGN AREA ==="
report_design_area
puts "=== CELL COUNT ==="
report_cell_usage
"""
    return _execute_openroad(tcl, working_dir=working_dir)

if __name__ == "__main__":
    mcp.run()
