# Intel Mac maintenance

This community fork tracks [Freefall](https://github.com/walidboulanouar/freefall).
The Intel port is in maintenance mode. The repository stays writable for
compatibility fixes, security updates and regressions. There is no scheduled
release cadence. Review upstream changes before merging. Keep new feature work
separate and only reconsider an upstream submission if the maintainer asks for
Intel support or changes the review priorities.

## What the seven-file patch did

[PR #3497](https://github.com/walidboulanouar/freefall/pull/3497) was closed
without merging. Its [original diff](https://github.com/walidboulanouar/freefall/pull/3497/files)
targets upstream commit `9c899c0`. The table describes that historical proposal.
Use the current fork for installation. The old instructions used ad hoc signing.

| File | Purpose |
| --- | --- |
| [README.md](../README.md) | Document the tested Mac, source prerequisites and lack of an Intel binary download. |
| [ApplicationNames.swift](../app/Sources/FreefallClient/ApplicationNames.swift) | Use the existing translation bundle fallback on Swift 6.0, whose macOS 15.2 SDK lacks the newer lookup overload. |
| [HeartbeatReuseTests.swift](../app/Tests/FreefallClientTests/HeartbeatReuseTests.swift) | Evaluate a throwing fixture before Swift 6.0 expands the comparison macro. |
| [UpdateCheck.swift](../app/Sources/FreefallCore/UpdateCheck.swift) | Let the backend detect the architecture when checking or downloading updates. |
| [UpdateCheckTests.swift](../app/Tests/FreefallCoreTests/UpdateCheckTests.swift) | Check that neither operation forces the Apple silicon platform. |
| [update.py](../src/freefall/update.py) | Return source rebuild guidance on Intel before looking up keys or querying the release feed. |
| [test_update.py](../tests/test_update.py) | Check the Intel result and its instructions. This release also checks that the instructions preserve signing. |

The fork also checks for Rust and Homebrew OpenSSL in [install.sh](../scripts/install.sh).
That convenience, Stays, SSH forwarding and Calculator planning are outside the
seven-file proposal. Stable signing comes from the upstream build scripts.
The test Mac's gateway, signing material, helper commands and model service
configuration are local to that installation.

## Review an upstream update

Start from a clean fork checkout. Confirm that `origin` points to your fork.
Add the upstream remote only once. Fetching does not change the installed app.

```sh
git remote -v
git remote add upstream https://github.com/walidboulanouar/freefall.git
git remote set-url --push upstream DISABLED
```

For each update, use a fresh branch in a disposable worktree. A separate
checkout keeps a running editable Python install on its current source.

```sh
git fetch origin main &&
git fetch upstream main &&
git log --oneline origin/main..upstream/main
```

If there are relevant updates, review their release notes and changes to the
installer, Swift client, updater, control authentication and dependencies.
Run the following in one shell, from the repository root.

```sh
base=$(git rev-parse upstream/main) &&
branch="sync/intel-$(git rev-parse --short upstream/main)" &&
git worktree add -b "$branch" "../freefall-intel-review" origin/main &&
cd ../freefall-intel-review &&
git merge --no-ff --no-commit "$base"
```

Resolve any conflicts, stage only reviewed resolutions and inspect the result.
Use `git merge --abort` in the review worktree to abandon an uncommitted merge.
Avoid running `make app` there. It changes the active app's Python configuration.

## Regression checks

On the Intel Mac, install the prerequisites in the [build guide](../README.md#build-on-intel).
Run these checks in the review worktree. The focused tests need no live model,
gateway credentials or travel accounts.

```sh
git diff --cached --check &&
uv venv --python 3.12 &&
export OPENSSL_DIR="$(brew --prefix openssl@3)" OPENSSL_STATIC=1 &&
uv pip install -e '.[dev,stays]' &&
.venv/bin/python -m pytest -q tests/test_update.py tests/test_bundle_signing.py \
  tests/test_glimmer_calculator.py tests/test_litellm_ssh.py tests/test_stays.py &&
app/scripts/test.sh --filter 'UpdateCheckTests|HeartbeatReuseTests' &&
(cd app && swift build -c release --product FreefallApp)
```

Check the detected platform using the candidate version. Expect
`darwin-x86_64`, `no_build` and source rebuild guidance. Stop if it offers an
Apple silicon download. Run the broader project tests before promoting a change.

```sh
version=$(.venv/bin/python -c 'import freefall; print(freefall.__version__)')
.venv/bin/python -m freefall.cli update check --json --current "$version"
```

When checks pass, commit the reviewed merge and push the branch to the fork.
Review it there and merge into the fork's main branch. Record the tested
upstream commit, OS, SDK, Python version and any failed or skipped tests.
Remove the review worktree from the original checkout once the merge is safe.

## Install and verify

1. Save the last working commit, app and matching Python environment. Finish
   active tasks. Follow the [update instructions](../README.md#update-without-losing-permissions)
   for your installation. Keep the original certificate and install location.
2. Compare the following before and after installation. A changed code hash
   is expected for a changed bundle. The designated requirement must match.
   For a standard source install, set `app=app/build/Freefall.app` instead.

   ```sh
   app="$HOME/Applications/Freefall.app"
   codesign --verify --strict "$app"
   codesign -dr - "$app"
   lipo -archs "$app/Contents/MacOS/Freefall"
   ```

3. Confirm the native executable includes `x86_64`. Check Screen Recording
   and Accessibility in the running app. With an authorised MCP client on a
   clean test desktop, use `freefall_observe` and confirm an image arrives.
   Use `freefall_act` to open Calculator, clear it and add two numbers.
   Verify the display independently. Repeat with different numbers after
   reinstalling, without granting permissions again.
4. If the identity changes or control fails, stop rollout and restore the
   previous signed app and matching backend. Keep the signing keychain intact.
5. Publish a source release from the tested fork commit using a tag such as
   `v0.6.0-intel.1`. Review every frame of public evidence. Exclude desktop
   captures, private logs, accounts, hostnames, addresses and signing material.
   The fork excludes Intel tags from the inherited binary packaging workflow.
