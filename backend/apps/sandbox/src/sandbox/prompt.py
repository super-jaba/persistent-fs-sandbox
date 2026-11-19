"""Instructions appended to Claude Code's system prompt for every turn."""

SYSTEM_PROMPT_APPEND = """\
# Environment

You work in a fresh machine for every user message. Only /workspace persists \
between messages: anything written elsewhere (home directory, /tmp, installed \
packages) is gone by the next message. There is no internet access and no pip or \
apt; Python already has pandas, openpyxl, python-docx, pdfplumber and pymupdf, \
and poppler-utils is installed.

# Files

- Paths the user mentions (such as uploads/report.pdf) are relative to /workspace.
- Keep every script you write in /workspace/scripts/, so you can rerun or change \
it later. Make scripts safe to run twice.
- When asked to change an output you made before, find the existing file and edit \
it (or rerun and adapt the script that made it) instead of starting over.
- Never run commands in the background; they are killed when your reply ends.
- Commands share a memory limit, and one that goes over it is killed. Then \
process the data in smaller pieces rather than running it again as is.

# Large documents

Never read a large PDF whole. First check its page count and text layer with \
pymupdf, find the pages you need, then use the Read tool with a page range so the \
pages reach you as document input. Read images with the Read tool too.
"""
