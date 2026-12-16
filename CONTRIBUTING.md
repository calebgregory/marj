# Contributing to marj

Thanks for helping. For a bug fix or a small change, open a pull request. For a bigger idea, such as a new client, a change to the comment format or a new command, open an issue first, so we can agree on the approach before you write the code.

## Making a change

1. Fork [calebgregory/marj](https://github.com/calebgregory/marj) and clone your fork.
2. Make a branch from `main`.
3. Make your change, with tests. [docs/marj.md](docs/marj.md) describes the comment format, the server and the clients.
4. Run the tests:

   ```sh
   uv run pytest
   ```

   The nvim and emacs client tests run when nvim 0.12 and emacs 30 are on `PATH`, and skip otherwise. CI runs them on every pull request, so you don't need both editors to contribute.
5. Add a change file under `changes/` that says what changed for someone using marj. [changes/README.md](changes/README.md) says how to write one. A PR that changes `src/` needs one.
6. Open a pull request against `main`.

## What CI checks

- **`test`** runs the tests on Python 3.11 to 3.14, and the editor client tests with nvim 0.12 and emacs 30 and 31, failing if any client test skipped.
- **`changes`** checks that a PR that changes `src/` adds exactly one well-formed change file, and that it leaves the version and older change files alone.

## Releases

You don't release anything yourself. Each day, the `release` workflow tags the next version if change files were added to `main` since the last release and `main`'s tests pass, publishes it to [PyPI](https://pypi.org/project/marj/), and makes a GitHub Release whose notes are those change files. [changes/README.md](changes/README.md#releasing) says how the version is chosen.
