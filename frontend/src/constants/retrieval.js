// Sidebar "Search" (backend: RETRIEVAL_SEARCH_TYPES in config.py) and MMR's "Variety".
export const SEARCH_TYPES = [
  {
    value: "similarity", label: "Similarity (closest chunks)",
    help: "Similarity: the chunks closest to the question. Best for a precise question. No extra cost.",
  },
  {
    value: "mmr", label: "MMR (relevant and varied)",
    help: "MMR: chunks close to the question but unlike each other, from a wider search. Best for broad questions that need many documents. No extra cost.",
  },
];
export const SEARCH_DEFAULT = "similarity";
export const VARIETY_DEFAULT = 50;   // % — MMR_VARIETY_DEFAULT_PCT in config.py

// Chapters can be chosen for up to this many selected books at once (MAX_CHAPTER_BOOKS in config.py).
export const MAX_CHAPTER_BOOKS = 3;
