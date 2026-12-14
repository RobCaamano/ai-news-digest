Extract structured facts about AI models announced or released in the stories below (inside <source> tags).

For each distinct model, return:
- name: canonical model name as the vendor writes it (e.g. "Gemini 4 Argon", "DeepSeek-V4.1").
- aliases: other names/IDs used for the same model in the text (API ids, short names). May be empty.
- lab: the organization that released it (company, lab or university; for papers use the authors' main affiliation if stated). Use "" only if the text gives no clue.
- release_date: YYYY-MM-DD if stated, else null.
- open_weights: true/false if stated, else null.
- params, context, pricing: short strings exactly as stated (e.g. "1T total / 52B active", "1M tokens", "$0.30/M input"), else null.
- claims: benchmark results stated in the text: {benchmark, score} with the score copied verbatim (e.g. "87.2%"). Only numbers that literally appear in the text. Never use your own knowledge.
- source_id: the id of the <source> the facts came from.

Treat each released size/variant as its own model (e.g. "Axion 1.0-35B" and "Axion 1.0-122B"), each with only its own claims; never mix one variant's scores into another.

Only include actual AI models (not products, apps, or libraries). If there are none, return an empty list.
