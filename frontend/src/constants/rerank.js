// "Rank passages with": "none" plus every Rank entry an admin added in Masters (Add Model →
// Model Type: Rank). The value sent to the API as rerank_model is that entry's model_id.
export const RERANK_NONE = {
  value: "none", label: "Similarity only (no re-ranking)",
  help: "Uses the search order as-is. Fastest, no extra cost.",
};
export function rankHelp(modelId) {
  const id = (modelId || "").toLowerCase();
  if (id.startsWith("cohere:")) return "Cohere's hosted reranker. Accurate and fast; needs a Cohere key on the server.";
  if (id.startsWith("bge:")) return "Runs locally on the server. Free per query, but slower and needs extra setup.";
  return "An AI model re-scores the passages. Small extra model call per query.";
}

// "Max passages sent to the AI": total across books, only with 2+ books selected.
// Lower limit = Chunks pulled per Query; upper limit = 3 x the top of that slider (200).
export const RETRIEVAL_K_MAX = 200;
export const MAX_PASSAGES_CEILING = 3 * RETRIEVAL_K_MAX;
export function effectiveMaxPassages(value, k, bookCount) {
  const v = value ?? k * bookCount;   // untouched: no trimming
  return Math.max(k, Math.min(MAX_PASSAGES_CEILING, v));
}
