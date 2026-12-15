"""Self-written agent tools (no agent framework): 12 tools, plain functions.

Read/compute:  list_files, read_file, analyze_data
Produce/LLM:   generate_outline, draft_slides, revise_deck, review_deck
Produce/render: render_pptx, render_preview, validate_deck
Organise:      write_file, delete_file
"""

from .registry import TOOL_NAMES, TOOL_SPECS, TOOLS, execute_tool, get_tool, tool_catalog

__all__ = ["TOOLS", "TOOL_SPECS", "TOOL_NAMES", "get_tool", "execute_tool", "tool_catalog"]
