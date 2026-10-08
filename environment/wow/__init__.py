import sys
from pathlib import Path

# The ServiceNow MCP server is vendored as a source tree with absolute imports.
_MCP_SRC = str(Path(__file__).resolve().parent / "servicenow-mcp" / "src")
if _MCP_SRC not in sys.path:
    sys.path.insert(0, _MCP_SRC)
