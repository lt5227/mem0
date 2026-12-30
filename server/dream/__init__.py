"""Dream for self-hosted Mem0: keep stored memories current as new ones arrive.

config      settings, stored in the app database
judge       prompts, and strict parsing of what the model answers
decisions   record, apply, reject and undo one lifecycle change
synthesis   write pattern memories that link to their evidence
runner      judge new memories, sweep for missed ones, backfill history
"""
