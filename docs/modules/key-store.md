# Secure key store

`dolioslib/key_store.py` is a reusable, provider-agnostic store for API keys
used by local and free-tier Dolios tools. Keys are plain files named
`<provider>.key` in one private directory. Nothing in the store, its errors,
or its reports contains key material.

## Everyday use

One command sets everything up. It creates the private directory and files
for you, asks for each key at a hidden prompt, and keeps an existing key when
you press Enter:

```bash
python3 scripts/free_tier.py keys setup
python3 scripts/free_tier.py keys setup --verify   # also runs a live check
```

Other commands:

```bash
python3 scripts/free_tier.py keys set openrouter              # hidden prompt
python3 scripts/free_tier.py keys set cohere --from-stdin     # read the key from a pipe
python3 scripts/free_tier.py keys set tavily --from-file PATH # read the key from a file
python3 scripts/free_tier.py keys status                     # add --json for machines
python3 scripts/free_tier.py keys doctor                     # add --fix to repair safe permission problems
python3 scripts/free_tier.py keys unset tavily
python3 scripts/free_tier.py keys init                       # optional; setup and set create the directory
```

Never pass a key as a command-line argument: it would be visible in the
process list and saved in shell history. The CLI rejects extra arguments
without repeating them.

`keys status` says, for each provider, whether a key is set and where it is
loaded from. `keys doctor` checks permissions and ownership, exits non-zero
on any security problem, and prints the exact fix command. `keys doctor --fix`
sets an owned directory to exactly 0700 and owned regular key files to exactly
0600, clearing any setuid, setgid, or sticky bits. `keys init --fix-perms` does
the same for the key directory. These repairs never follow or repair symlinks,
never change hardlinked files or files owned by someone else, and never touch a
store inside a git checkout. For a store inside a git checkout, `keys doctor`
tells you to choose a directory outside any git checkout.

Every `keys` command accepts `--key-dir DIR`.

## Where keys live

The key directory is chosen in this order:

1. `--key-dir DIR`
2. `DOLIOS_KEY_DIR`
3. `DOLIOS_FREE_TIER_KEYS_DIR` (kept for compatibility)
4. `$XDG_CONFIG_HOME/dolios/keys` when `XDG_CONFIG_HOME` is absolute
5. `~/.config/dolios/keys`

When no directory was chosen explicitly (cases 4 and 5), a provider that has
no file in the primary store is also looked up in the older locations
`$XDG_CONFIG_HOME/free-tier-keys` and `~/.config/free-tier-keys`. An explicit
directory is never combined with those older locations. New keys are always
written to the primary directory.

## Which key is used

For a provider name matching `^[a-z0-9][a-z0-9_-]{0,63}$` (for example
`openrouter`):

1. `OPENROUTER_API_KEY` (the provider name uppercased, `-` replaced by `_`, plus `_API_KEY`)
2. the file named by `OPENROUTER_API_KEY_FILE`
3. `<key_dir>/openrouter.key`, then the older locations described above

An explicit source that is set but unusable is an error. Dolios does not
silently fall back to another key.

## Security checks

Reads and writes fail closed when:

- the provider name is invalid or contains a path separator;
- the key directory or a key file is a symlink (files are opened with `O_NOFOLLOW`);
- the key directory or key file is inside a git checkout (any ancestor holds a `.git` file or directory). Both the given path and the path with symlinks resolved are checked, including when the final directory does not exist yet, so a symlinked parent directory cannot lead into a checkout;
- the key directory is not owned by the current user, or its mode is not exactly 0700 (including setuid, setgid, and sticky bits);
- a key file is not a regular file, has more than one hard link, is not owned by the current user, or its mode is not exactly 0600 (including setuid, setgid, and sticky bits);
- the key is empty, whitespace only, too large, or contains whitespace, NUL, or other control characters. A trailing newline is removed.

The same file checks apply to files named by `*_API_KEY_FILE`. Their parent
directory is not required to be 0700, because it may be a shared secrets
mount, but it must be outside every git checkout.

Writes create the directory with mode 0700, write a temporary file created
with `O_CREAT | O_EXCL | O_NOFOLLOW` and mode 0600, `fsync` it, then rename it
over the target, so a key is never world-readable even briefly. `setup` and
`set` create the directory automatically and tighten an owned directory with
loose permissions.

`keys unset` refuses to remove a symlinked key file and leaves both the symlink
and its target unchanged.

## Library API

- `resolve_key_dir(key_dir=None)`
- `load_key(provider, key_dir=None)`
- `locate_key(provider, key_dir=None)` (includes the key for callers; reports use `status`)
- `set_key(provider, value, key_dir=None)`
- `unset_key(provider, key_dir=None)`
- `ensure_dir(key_dir=None, fix_perms=True)`
- `status(providers, key_dir=None)`
- `doctor(providers, key_dir=None, fix=False)`

Failures raise `KeyStoreError`, whose message is safe to print and whose
optional `fix` attribute names a remediation command.

## Tests

`python3 -m unittest tests.test_key_store tests.test_free_tier_providers`
