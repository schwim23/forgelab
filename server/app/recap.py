"""Optional two-line recap through the Claude API.

Not built in M1: POST /sessions/{id}/recap returns 501. In M6 this module will call the
Claude API only when RECAP_ENABLED=true, with the key and RECAP_MODEL from .env, sending
session numbers only, and a failed call will never block saving a session.
"""
