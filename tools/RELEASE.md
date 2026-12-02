Publication integrity
=====================

`python3 tools/release_tree.py build` builds into a new empty directory.
It replaces `dist` only after a successful build and records each output
file and its SHA-256 hash in `.release-manifest.json`.

`python3 tools/release_tree.py verify dist` rejects added, missing or
modified files. `python3 tools/release_tree.py publish dist DESTINATION`
verifies a separate snapshot before copying the listed files. Existing
unmanaged downloads remain in the destination.

Run `python3 -m unittest discover -s tests -p test_release_tree.py -v`.
CI runs these regressions against the proposed commit, performs a full
build with the new builder, and requires that job before deployment.
Each branch build also clears the old generated directory.
