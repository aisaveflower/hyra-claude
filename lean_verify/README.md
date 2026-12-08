# Lean 4 checks

The local machine has Lean 4 + Mathlib under `~/.elan` and a built Mathlib project whose path is
set by `HY4_LEAN_PROJECT`.  `run_lean.py` checks a workspace's `verify.lean` with that project's
oleans:

```bash
python lean_verify/run_lean.py --file runs/HYM006/workspace/verify.lean --out runs/HYM006/lean.json
```

A file containing `sorry`/`admit` is rejected.  The check covers the finite/computational
skeleton — tables, exact identities, small-case inequalities, explicit counterexamples — not the
general mathematical argument.  It is **optional** and off by default: `run.py --lean` appends a
policy asking the agent to leave such a `verify.lean`, and after the run `run.py` executes this
checker and stores the result in `lean.json` and `metadata.json["lean"]`.  Without `--lean` the
reproduction runs exactly as before.

`examples/HYM002.lean` verifies the binomial-convolution definition, the first values, and the
log-balanced inequalities for n = 2..15 by `native_decide` (about 20 s).

The Mathlib project is a local external dependency and is not committed.
