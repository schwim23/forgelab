"""The MCP server: lets an AI client read one person's training, and nothing else.

It's its own process (`python -m app.mcp_server`) with its own database login, which can only read:

- auth.py    who is asking. The only part OAuth will change.
- reader.py  the read-only database session, for one person.
- data.py    what each tool returns, from the same queries the app uses.
- server.py  the tools, and the HTTP app at /mcp.
- role.py    makes the read-only database login.
- keys.py    makes a temporary key for local testing.
"""
