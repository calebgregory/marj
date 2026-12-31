# Contributing to marj

Thanks for helping. For a bug fix or a small change, open a pull request. For a bigger idea, such as a new client, a change to the comment format or a new command, open an issue first, so we can agree on the approach before you write the code.

## Making a change

1. Fork [calebgregory/marj](https://github.com/calebgregory/marj) and clone your fork.
2. Make a branch from `main`.
3. Make your change, with tests. [docs/marj.md](docs/marj.md) describes the comment format, the server and the clients.
4. Run the tests:

   ```sh
   uv run pytest
   (cd kint && uv run pytest)
   (cd peop && uv run pytest)
   ```

   The last two are for projects of their own: [kint](kint/README.md), marj's notification store, in `kint/`, and [peop](peop/README.md), which knows who the person is, in `peop/`.

   The nvim and emacs client tests run when nvim 0.12 and emacs 30 are on `PATH`, and skip otherwise. CI runs them on every pull request, so you don't need both editors to contribute.
5. Add a change file that says what changed for someone using marj. [changes/README.md](changes/README.md) says how to write one. A PR that changes `src/` needs one in `changes/`, a PR that changes `kint/src/` needs one in `kint/changes/`, and a PR that changes `peop/src/` needs one in `peop/changes/`.
6. Open a pull request against `main`.

## What CI checks

- **`test`** runs the tests on Python 3.11 to 3.14, kint's and peop's tests on the same versions, and the editor client tests with nvim 0.12 and emacs 30 and 31, failing if any client test skipped.
- **`changes`** checks that a PR that changes `src/` adds exactly one well-formed change file to `changes/`, that one that changes `kint/src/` or `peop/src/` adds exactly one to that project's `changes/`, and that it leaves the versions and older change files alone.

## Releases

You don't release anything yourself. marj, kint and peop have versions of their own, and each day the `release` workflow releases each one that has new change files on `main`, if `main`'s tests pass. It tags the next version (`v0.5.0` for marj, `kint-v0.1.0` for kint, `peop-v0.1.0` for peop), publishes it to PyPI ([marj](https://pypi.org/project/marj/), [kint](https://pypi.org/project/kint/), [peop](https://pypi.org/project/peop/)), and makes a GitHub Release whose notes are those change files. kint and peop go first, and marj waits for them. [changes/README.md](changes/README.md#releasing) says how the version is chosen.

When marj starts to use something new in kint or peop, raise its minimum in marj's `pyproject.toml` (`"kint>=0.2.0"`) to the release that has it, or will have it. The minimum names the oldest release marj works with, so leave it alone otherwise. The tests here always run against the kint and peop in your checkout, so they can't tell you when it is too low.
