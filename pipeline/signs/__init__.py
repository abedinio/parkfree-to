"""Street-level sign check with Mapillary (make signs; not part of make all or the weekly rebuild).

fetch.py   map features (traffic signs, parking meters, hydrants) in the review areas -> data/raw/mapillary/
The access token is read from MAPILLARY_TOKEN (environment or the git-ignored .env) and sent only in the
Authorization header. It is never printed, logged or written anywhere else.
"""
