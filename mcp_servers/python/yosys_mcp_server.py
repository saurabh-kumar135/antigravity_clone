#!/usr/bin/env python3
"""
Yosys MCP Server
=================
Model Context Protocol (MCP) server for Yosys Open Synthesis Suite.
Provides AI agents with tools for RTL synthesis, technology mapping,
cell statistics, and circuit diagram generation.
"""
import os
import subprocess
from typing import List, Optional
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("yosys-server")

def _execute_yosys(commands: str, working_dir: Optional[str] = None) -> str:
    """Runs commands through Yosys non-interactively."""
    cmd = ["yosys", "-p", commands]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            cwd=working_dir or os.getcwd(),
            timeout=180
        )
        output = result.stdout.strip()
        if result.returncode != 0:
            output += f"\n[ERROR - EXIT CODE {result.returncode}]:\n{result.stderr.strip()}"
        return output if output else "Executed successfully with no output."
    except subprocess.TimeoutExpired:
        return "Error: Yosys execution timed out (180s limit)."
    except FileNotFoundError:
        return "Error: 'yosys' executable not found on PATH."
    except Exception as e:
        return f"Unexpected error: {str(e)}"

@mcp.tool()
def execute_yosys_commands(commands: str, working_dir: Optional[str] = None) -> str:
    """
    Execute custom Yosys commands or a mini-script.
    Example: "read_verilog alu.v; synth -top alu; stat"
    """
    return _execute_yosys(commands, working_dir=working_dir)

@mcp.tool()
def synthesize_rtl(
    verilog_files: List[str],
    top_module: str,
    output_netlist: str,
    liberty_file: Optional[str] = None,
    working_dir: Optional[str] = None
) -> str:
    """
    Synthesizes Verilog RTL into a gate-level Verilog netlist.
    Optionally maps to a target standard cell library (.lib).
    """
    reads = "\n".join([f"read_verilog {f}" for f in verilog_files])
    if liberty_file:
        tcl = f"""
{reads}
hierarchy -check -top {top_module}
proc; opt; fsm; opt; memory; opt
techmap; opt
dfflibmap -liberty {liberty_file}
abc -liberty {liberty_file}
clean
write_verilog -noattr {output_netlist}
stat -liberty {liberty_file}
"""
    else:
        tcl = f"""
{reads}
hierarchy -check -top {top_module}
synth -top {top_module}
write_verilog -noattr {output_netlist}
stat
"""
    return _execute_yosys(tcl, working_dir=working_dir)

@mcp.tool()
def get_circuit_statistics(
    file_path: str,
    top_module: Optional[str] = None,
    liberty_file: Optional[str] = None,
    working_dir: Optional[str] = None
) -> str:
    """
    Inspects an RTL or netlist Verilog file and reports gate count,
    flip-flop count, wire count, and cell area.
    """
    top_str = f"hierarchy -check -top {top_module};" if top_module else "hierarchy -auto-top;"
    lib_str = f"-liberty {liberty_file}" if liberty_file else ""
    tcl = f"read_verilog {file_path}; {top_str} proc; opt; stat {lib_str}"
    return _execute_yosys(tcl, working_dir=working_dir)

@mcp.tool()
def generate_circuit_diagram(
    verilog_file: str,
    top_module: str,
    output_dot: str,
    working_dir: Optional[str] = None
) -> str:
    """
    Generates a Graphviz (.dot) schematic diagram of the given RTL or netlist.
    """
    tcl = f"""
read_verilog {verilog_file}
hierarchy -check -top {top_module}
proc; opt
show -format dot -prefix {output_dot.replace('.dot', '')} {top_module}
"""
    return _execute_yosys(tcl, working_dir=working_dir)

if __name__ == "__main__":
    mcp.run()
