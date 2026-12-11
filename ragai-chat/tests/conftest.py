import os

# Unit tests use lexical retrieval only, so they run without downloading a model.
os.environ.setdefault("HUURRAG_RETRIEVAL", "bm25")
