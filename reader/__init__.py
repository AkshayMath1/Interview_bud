"""The reader: turns one file (PDF, Word, HTML, Markdown, CSV, text, image) into blocks.

It runs in its own container (deploy/reader/Dockerfile), because Docling needs PyTorch and
the HTML pictures need a browser: about 3.9 GB that nothing else should carry. The app sends
it a file and gets blocks back; it calls no model and keeps nothing.
"""
