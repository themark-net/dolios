# Strata + Qwen4-35B-A3B stack: intake and prep (2026-12-18)

Scope: catalog refresh and host readiness for the local stack in the @DoomerTapes post (https://x.com/DoomerTapes/status/2133999720863511013). No GPU run, no model-weight download, no Strata execution.

## Catalog

| Card | Before | After |
|---|---|---|
| `strata` | I2, no pin, engine 0.1.58 evidence | I2, pinned v0.2.34 `eb6613fa60b2cf8ce565bd240950988ff67baf22` (MIT), prebuilt hip-halo engine 0.1.84 checksums recorded |
| `qwen4-35b-a3b` | I0, ggml-org sizes only | I0, ISTA-DASLab, unsloth and Strata pack sizes recorded, 2026-12-07 trial result linked |
| `qwen4-35b-a3b-disciplined` | not cataloged | I0, Entry 239, pin `e2a9e0930fa76f50213d536d48dc7c73f5cd15c6` (Apache-2.0) |

Catalog: 196 -> 197 cards (I0 103 -> 104).

## Upstream

- Strata v0.2.34 (published 2026-12-17 22:58 PT). Qwen4-35B-A3B runs on the main `strata` engine on every AMD card. Linux Strix Halo uses engine variant `linux-x86_64-hip-halo`.
- `strata-engine-0.1.84-linux-x86_64-hip-halo.tar.gz`: 305,534,933 bytes, sha256 `98d3eb531a985e6067795b659d7aa0c269d5577a10a2376433c5a658ca43c680`, matches `SHA256SUMS.txt`. Bundles its own HIP runtime, rocBLAS and hipBLASLt 1.4.1 with gfx1151 kernels. `ldd` on every binary and library: no missing dependency. Needs only libc, libstdc++ and the kernel amdgpu driver.
- `strata-control-0.1.84-linux-x86_64.tar.gz`: 96,857,790 bytes, sha256 `31dba1e9187041191e783fcfb5c0c9c1e65d96351fcad913d6f6f0851fc609c7`, matches. `COMMIT` is `eb6613fa`.
- `jordan01236/strata-qwen4` @ `a0afda2f052cb21565847d570bb2b9d96f3ef00d` (2026-12-05): community patch on Strata base `781d7d55a` to load Unsloth Qwen4 GGUFs with MTP on RDNA3/RDNA4, built with TheRock ROCm 7.13 and Ninja. Not needed for v0.2.34 on gfx1151, which loads those GGUFs itself.

## Download sizes (Hugging Face tree API, bytes)

| Build | Files | Total | Over 25 GB |
|---|---|---:|---|
| ISTA-DASLab GSQ-RCO IQ3_XXS, model file only | 15,537,914,144 | 15.54 GB | no |
| IQ3_XXS + n-gram table Q8_0 | + 21,760,487,616 | 37.30 GB | yes |
| IQ3_XXS + n-gram table BF16 | + 40,960,917,696 | 56.50 GB | yes |
| unsloth UD-Q4_K_XL | 24,719,106,144 + 11,520,258,240 | 36.24 GB | yes |
| unsloth UD-Q8_K_XL | 40,530,169,952 + 21,760,487,616 | 62.29 GB | yes |
| Disciplined IQ3_XXS-Q8 | 16,088,351,008 + 11,520,258,240 | 27.61 GB | yes |
| strata-engine Balanced-v3 `.strata` | 24,869,666,816 | 24.87 GB | no |
| strata-engine Balanced `.strata` | 22,636,199,936 | 22.64 GB | no |

The IQ3_XXS model file does not run alone: its second shard is the n-gram table.

Already on this host: ggml-org Qwen4-35B-A3B Q4_K_M (3 shards, 32.9 GB) from the 2026-12-04 trial, in an archive folder, all three sha256 match upstream. A Strata trial on that file needs no new pull.

## Host readiness (nimo, read-only)

- AMD Ryzen AI MAX+ 395, Radeon 8060S, `gfx1151`. ROCm/HIP 7.1.1 (Ubuntu packages). `/dev/kfd` present; user is in `render` and `video`.
- Memory: 16 GiB VRAM carve-out, 96 GiB GTT, 107 GiB RAM (about 47 GiB available at check time).
- Disk: 212 GB free on `/home`.
- Toolchain: gcc/g++ 15.2, clang 21, cmake 4.2.3, hipcc 7.1. ninja, hipBLASLt and Rust are not installed. Only a source build needs them; the prebuilt hip-halo engine does not.
- Strata's Strix Halo notes name TheRock ROCm 7.14.1 for source builds. The prebuilt engine carries its own runtime, so the system 7.1.1 is not a blocker for it.
- No current Strata install. The November trial install and the Qwen3.6 GGUF are in an archive folder.

## Rule state

- `strata`: `--launch-check` -> `skip gpu-driver`. The GPU block is approved in the ops approvals (2026-11-10), so the card waits for the GPU lane driver, not for a new approval. `--dry-run`: ceiling already I3.
- `qwen4-35b-a3b`: `--launch-check` -> `skip HS-pull-over-25gb-unapproved`; `--dry-run` refuses on the same rule. No pull-over-25gb approval row exists for it.
- `qwen4-35b-a3b-disciplined`: I0; its 27.61 GB GGUF is over 25 GB.

## Next

1. Unpack the verified hip-halo engine and control under `$DOLIOS_TMP` (about 0.4 GB, no GPU).
2. Strata smoke on the existing ggml-org Q4_K_M file, or on a pull the operator approves. GPU run under the existing strata GPU approval.
3. Any IQ3_XXS, unsloth or Disciplined download over 25 GB waits for a pull-over-25gb approval.
