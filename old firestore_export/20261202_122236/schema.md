# Firestore schema (inferred from the data)

Exported 2026-12-02T06:53:44+00:00. A field missing from some documents is optional in practice.

## `book_categories` — 3 document(s)

| Field | Type(s) | In docs | Example |
|---|---|---|---|
| `created_at` | string | 3/3 | "2026-10-31T06:44:47.900734+00:00" |
| `name` | string | 3/3 | "History" |

## `book_review_users` — 2 document(s)

| Field | Type(s) | In docs | Example |
|---|---|---|---|
| `admin` | string | 1/2 | "Y" |
| `city` | string | 1/2 | "Kolkata" |
| `email` | string | 1/2 | "c@c.com" |
| `first_name` | string | 1/2 | "Sudip" |
| `last_name` | string | 1/2 | "Chatterjee" |
| `pin` | string | 1/2 | "700001" |
| `state` | string | 1/2 | "West Bengal" |
| `token_balances` | map | 2/2 |  |
| `token_balances.google_genai:gemini-2.5-flash-lite` | map | 2/2 |  |
| `token_balances.google_genai:gemini-2.5-flash-lite.free_granted` | boolean | 1/2 | true |
| `token_balances.google_genai:gemini-2.5-flash-lite.free_granted_input` | number | 2/2 | 900.0 |
| `token_balances.google_genai:gemini-2.5-flash-lite.free_granted_output` | number | 2/2 | 2000.0 |
| `token_balances.google_genai:gemini-2.5-flash-lite.input` | number | 2/2 | -294.0 |
| `token_balances.google_genai:gemini-2.5-flash-lite.output` | number | 2/2 | 1619.0 |
| `token_balances.google_genai:gemini-3.5-flash-lite` | map | 1/2 |  |
| `token_balances.google_genai:gemini-3.5-flash-lite.free_granted_input` | number | 1/2 | 10000.0 |
| `token_balances.google_genai:gemini-3.5-flash-lite.free_granted_output` | number | 1/2 | 10000.0 |
| `token_balances.google_genai:gemini-3.5-flash-lite.input` | number | 1/2 | 5374.0 |
| `token_balances.google_genai:gemini-3.5-flash-lite.output` | number | 1/2 | 8726.0 |
| `token_balances.gpt-4.1` | map | 1/2 |  |
| `token_balances.gpt-4.1.free_granted` | boolean | 1/2 | true |
| `token_balances.gpt-4.1.free_granted_input` | number | 1/2 | 1200.0 |
| `token_balances.gpt-4.1.free_granted_output` | number | 1/2 | 2000.0 |
| `token_balances.gpt-4.1.input` | number | 1/2 | 1700.0 |
| `token_balances.gpt-4.1.output` | number | 1/2 | 4000.0 |

## `book_review_users/{id}/payments` — 15 document(s)

| Field | Type(s) | In docs | Example |
|---|---|---|---|
| `aggregated_input_tokens` | number | 15/15 | 0.0 |
| `aggregated_output_tokens` | number | 15/15 | 0.0 |
| `amount_paid_usd` | number | 15/15 | 0.02625 |
| `created_at` | string | 15/15 | "2026-08-28T00:00:00+00:00" |
| `effective_date` | string | 2/15 | "2026-08-28" |
| `gst_amount_usd` | number | 15/15 | 0.0 |
| `gst_pct` | number | 15/15 | 0.0 |
| `input_token_limit_granted` | number | 15/15 | 10000.0 |
| `is_free_grant` | boolean | 4/15 | true |
| `legacy_model_id` | string | 15/15 | "google_genai:gemini-3.7-flash" |
| `migrated_to_wallet` | boolean | 12/15 | true |
| `output_token_limit_granted` | number | 15/15 | 5000.0 |
| `razorpay_order_id` | string | 11/15 | "order_TX6AwMkGHCxECi" |
| `razorpay_payment_id` | string | 11/15 | "pay_TX6JvJDWC5Wxik" |
| `service_charge_pct` | number | 15/15 | 0.0 |
| `service_charge_usd` | number | 15/15 | 0.0 |
| `status` | string | 15/15 | "scheduled" |
| `total_charged_usd` | number | 15/15 | 0.0 |

## `book_review_users/{id}/payments/{id}/token_log` — 39 document(s)

| Field | Type(s) | In docs | Example |
|---|---|---|---|
| `input_tokens` | integer | 39/39 | 363 |
| `output_tokens` | integer | 39/39 | 621 |
| `timestamp` | string | 39/39 | "2026-09-02T16:57:17.089928+00:00" |

## `book_review_users/{id}/wallet` — 3 document(s)

| Field | Type(s) | In docs | Example |
|---|---|---|---|
| `balance_usd` | number | 3/3 | 9.989647 |
| `legacy_migrated` | boolean | 3/3 | true |
| `legacy_migrated_usd` | number | 3/3 | 9.989647 |
| `updated_at` | string | 3/3 | "2026-12-01T07:41:56.540157+00:00" |

## `book_review_users/{id}/wallet_usage` — 271 document(s)

| Field | Type(s) | In docs | Example |
|---|---|---|---|
| `cost_usd` | number | 271/271 | 2.0000000000000002e-07 |
| `detail` | string | 271/271 | "google_genai:gemini-3.8-flash-lite-tts" |
| `input_tokens` | integer | 271/271 | 1 |
| `kind` | string | 271/271 | "embedding" |
| `label` | string | 271/271 | "QueryEmbedding" |
| `output_tokens` | integer | 271/271 | 0 |
| `reasoning_tokens` | integer | 51/271 | 0 |
| `timestamp` | string | 271/271 | "2026-10-31T16:50:27.082909+00:00" |

## `book_reviews` — 4 document(s)

| Field | Type(s) | In docs | Example |
|---|---|---|---|
| `author` | string | 4/4 | "Srima" |
| `avg_tokens_per_paragraph` | number | 2/4 | 43.3 |
| `category` | string | 3/4 | "Theology" |
| `chapters` | array<map> | 2/4 | [{"start_pos": 22142, "name": "Inductive Reasons for the Wave Mechanics"}, {"sta… |
| `chunk_count` | integer | 3/4 | 2530 |
| `comment` | string | 4/4 | "Extracted English text from the book" |
| `date` | string | 4/4 | "1903" |
| `embedded_at` | string | 3/4 | "2026-08-29T14:42:13.439090+00:00" |
| `faiss_index` | string | 3/4 | "FAISS/Manu_Smriti_English_Verses" |
| `file_name` | string | 4/4 | "Kathamrita volume-1.pdf" |
| `max_tokens_in_paragraph` | integer | 2/4 | 102 |
| `min_tokens_in_paragraph` | integer | 2/4 | 4 |
| `title` | string | 4/4 | "Kathamrita Vol 1" |
| `total_paragraphs` | integer | 2/4 | 2532 |

## `classroom_answers` — 8 document(s)

| Field | Type(s) | In docs | Example |
|---|---|---|---|
| `answer_chars` | integer | 8/8 | 1080 |
| `answered_at` | string | 8/8 | "2026-11-22T18:56:57.745235+00:00" |
| `asked_at_position_s` | number | 8/8 | 0.0 |
| `asked_by` | string | 8/8 | "Sudip Chatterjee (teacher)" |
| `asked_by_teacher` | boolean | 8/8 | true |
| `book_title` | string | 8/8 | "Theoretical Physics 6 Quantum Mechanics - Basics" |
| `call_cost_usd` | number | 6/8 | 0.003211 |
| `call_input_tokens` | integer | 6/8 | 3436 |
| `call_output_tokens` | integer | 6/8 | 872 |
| `call_reasoning_tokens` | integer | 1/8 | 0 |
| `class_code` | string | 8/8 | "gnFNEf9k7KcX" |
| `cost_usd` | number | 8/8 | 0.003211 |
| `estimated` | boolean | 8/8 | false |
| `focused_context` | boolean | 1/8 | true |
| `input_tokens` | integer | 8/8 | 3436 |
| `lecture_title` | string | 8/8 | "Explain Schrodinger equation in minute details like an experienced teacher in q… |
| `model_id` | string | 8/8 | "google_genai:gemini-3.5-flash-lite" |
| `output_tokens` | integer | 8/8 | 872 |
| `question` | string | 8/8 | "what wave function" |
| `reasoning_tokens` | integer | 1/8 | 0 |
| `record_id` | string | 8/8 | "hq8il9WqeQviabQ3KiSz" |
| `seconds` | number | 8/8 | 9.2 |
| `shared_by` | integer | 6/8 | 1 |
| `teacher_email` | string | 8/8 | "c@c.com" |
| `thinking` | string | 1/8 | "default" |

## `classroom_sessions` — 12 document(s)

| Field | Type(s) | In docs | Example |
|---|---|---|---|
| `answers` | integer | 12/12 | 0 |
| `batch` | boolean | 8/12 | true |
| `book_title` | string | 12/12 | "Theoretical Physics 6 Quantum Mechanics - Basics" |
| `chapter` | string | 2/12 |  |
| `code` | string | 12/12 | "-IL7EDYuQtJb" |
| `context_source` | string | 12/12 | "search" |
| `cost_usd` | number | 12/12 | 0.0 |
| `created_at` | string | 12/12 | "2026-11-26T12:13:03.646637+00:00" |
| `focused_context` | boolean | 7/12 | false |
| `input_tokens` | integer | 12/12 | 0 |
| `lecture_indexed` | boolean | 2/12 | true |
| `lecture_model_id` | string | 12/12 | "google_genai:gemini-3.5-flash-lite" |
| `lecture_title` | string | 12/12 | "Explain Schrodinger equation in minute details like an experienced teacher in q… |
| `material` | string | 1/12 | "auto" |
| `material_effective` | string | 1/12 | "full" |
| `mode` | string | 12/12 | "count" |
| `model_id` | string | 12/12 | "google_genai:gemini-3.5-flash-lite" |
| `output_tokens` | integer | 12/12 | 0 |
| `record_id` | string | 12/12 | "hq8il9WqeQviabQ3KiSz" |
| `rerank_model` | string | 2/12 | "none" |
| `status` | string | 12/12 | "open" |
| `teacher_email` | string | 12/12 | "c@c.com" |
| `teacher_name` | string | 12/12 | "Sudip Chatterjee" |
| `thinking` | string | 8/12 | "default" |
| `threshold` | integer | 12/12 | 5 |
| `updated_at` | string | 3/12 | "2026-11-22T18:42:15.176436+00:00" |

## `model_pricing` — 10 document(s)

| Field | Type(s) | In docs | Example |
|---|---|---|---|
| `billing` | string | 10/10 | "token" |
| `display_name` | string | 10/10 | "BGE Reranker Base" |
| `gst_pct` | number | 10/10 | 0.0 |
| `max_tokens` | integer | 10/10 | 2048 |
| `model_id` | string | 10/10 | "bge:BAAI/bge-reranker-base" |
| `model_type` | string | 10/10 | "rank" |
| `pricing_schedule` | array<map> | 10/10 | [{"output_price_usd": 0.0, "input_token_limit": 0, "input_price_usd": 0.0, "effe… |
| `profit_pct` | number | 10/10 | 0.0 |
| `reasoning` | boolean | 5/10 | true |

## `model_thinking_levels` — 3 document(s)

| Field | Type(s) | In docs | Example |
|---|---|---|---|
| `levels` | array<map> | 3/3 | [{"value": "minimal", "order": 1, "name": "Minimal"}, {"value": "low", "order": … |
| `model_id` | string | 3/3 | "google_genai:gemini-3.5-flash-lite" |
| `parameter` | string | 3/3 | "thinking_level" |
| `updated_at` | string | 3/3 | "2026-11-23T07:25:39.449341+00:00" |
| `updated_by` | string | 3/3 | "c@c.com" |

## `query_analyses` — 11 document(s)

| Field | Type(s) | In docs | Example |
|---|---|---|---|
| `answer` | string | 7/11 | "Certainly! Let’s take a deep, thorough walk through the chapter “Schrödinger Eq… |
| `audio_cost_usd` | number | 3/11 | 0.109128 |
| `audio_created_at` | string | 3/11 | "2026-11-26T06:02:53.672106+00:00" |
| `audio_model` | string | 3/11 | "google_genai:gemini-3.8-flash-lite-tts" |
| `audio_path` | string | 3/11 | "Book Review/Theoretical Physics 6 Quantum Mechanics - Basics/gemini-3.5-flash-l… |
| `audio_seconds` | number | 3/11 | 2695.5 |
| `audio_voice` | string | 3/11 | "Charon" |
| `book_file_name` | string | 11/11 | "bunch of thoughts.docx" |
| `book_title` | string | 11/11 | "Bunch of Thoughts" |
| `context_path` | string | 1/11 | "Book Review/Theoretical Physics 6 Quantum Mechanics - Basics/gemini-3.5-flash-l… |
| `created_at` | string | 11/11 | "2026-09-03T08:24:29.688491+00:00" |
| `lecture_chunk_size` | integer | 2/11 | 400 |
| `lecture_chunks` | integer | 2/11 | 217 |
| `lecture_index_error` | null | 2/11 |  |
| `lecture_index_model` | string | 2/11 | "models/gemini-embedding-2" |
| `lecture_index_path` | string | 2/11 | "Book Review/Theoretical Physics 6 Quantum Mechanics - Basics/gemini-3.5-flash-l… |
| `lecture_indexed_at` | string | 2/11 | "2026-11-26T17:30:06.433014+00:00" |
| `model_id` | string | 11/11 | "google_genai:gemini-3.5-flash-lite" |
| `model_name` | string | 11/11 | "gemini-3.5-flash-lite" |
| `pdf_path` | string | 11/11 | "Book Review/Bunch of Thoughts/gemini-3.5-flash-lite/book_review_analysis_202609… |
| `question` | string | 11/11 | "Highlight key points of the chapter" |
