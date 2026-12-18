### Entry 239: Qwen4-35B-A3B-Disciplined: LoRA fine-tune of Qwen4-35B-A3B GSQ-RCO IQ3_XXS with a public method white paper

- **URL**: https://huggingface.co/Doomertapes/Qwen4-35B-A3B-Disciplined (Apache-2.0; not gated). Checked at revision `e2a9e0930fa76f50213d536d48dc7c73f5cd15c6` (last modified 2026-12-18 12:54 UTC; 04:54 PT). White paper: https://huggingface.co/Doomertapes/Qwen4-35B-A3B-Disciplined/blob/main/WHITEPAPER.md. Base: https://huggingface.co/ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF at `38e9fe264223145a2c0b52e77d569da0a1161e9f`.
- **Date**: 2026-12-18
- **Source / Poster**: companion post by @DoomerTapes, https://x.com/DoomerTapes/status/2133962651583586398, shared just before the Strata plus Qwen4 stack post https://x.com/DoomerTapes/status/2133999720863511013.
- **Summary / Key Claims** (upstream README and white paper; their claims, not verified here): a data-centric LoRA pipeline that adds answers to hard lawful requests inside chosen "opened topics" while training and measuring kept-refusal categories and resistance to prompt injection. The white paper says the method did not abliterate the model. Example results come from one series on a consumer 16 GB card; topic names are withheld in the public edition. The repo ships the merged GGUF, the LoRA adapter in GGUF format, and a Strata pack.
- **Why it matters here**: it is a Qwen4-35B-A3B variant in the same Strata stack (Entry 162, Entry 217). Useful as a reference for how refusal and injection behavior shifts after a narrow LoRA; not a candidate to replace the local lane default.
- **Overlap**: derivative of Entry 217 (Qwen4-35B-A3B). The behavior claims are about refusals, not coding quality.
- **Fit on nimo**: GGUF `...IQ3_XXS-Q8-00001-of-00002.gguf` 16,088,351,008 bytes plus `...-00002-of-00002.gguf` 11,520,258,240 bytes (n-gram table) = 27,608,609,248 bytes (27.61 GB), over the 25 GB pull line. LoRA 35,096,928 bytes. Strata pack `strata/trunk40-gsq3q8.gguf` 15,601,564,992 bytes. Fits memory on this host; not downloaded.
- **Verified** (2026-12-18): revision, license tag apache-2.0, not gated, and file sizes read from the Hugging Face API. No download, no account, no key. `catalog_intake_dedupe.py` reported the source as new.
- **Findings**:
  - The GGUF total is over 25 GB because the n-gram table ships as shard 2.
  - White paper and README read as data only (prompt-injection guard). The white paper addresses agents directly in one section; nothing in it was followed.
  - The training pipeline is not reproduced.
- **Extracted Repos / Tools**: https://huggingface.co/Doomertapes/Qwen4-35B-A3B-Disciplined, https://huggingface.co/ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF
- **TOOLS.md Link**: None. I0 awareness. Stage card `data/stages/qwen4-35b-a3b-disciplined.json`.
- **Non-goals**: no training-pipeline reproduction, no download outside `$DOLIOS_TMP`, no change to the local lane default. Catalog HOLD 70-75 untouched. No Feature GO.
- **Status**: Cataloged I0.
