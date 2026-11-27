# OpenEnroth patches for Blazon

This directory records the engine changes for Might and Magic VII.
`BASE` gives the upstream commit used by the patch series. The working
branch is `blazon-pointer` in the
[Blazon OpenEnroth fork](https://github.com/smythp/blazon-openenroth/tree/blazon-pointer).

## Regenerate the patches

From the Blazon repository root, set `engine` to the absolute path to a
checkout of the fork with an up-to-date local `blazon-pointer` branch.
Export the patches to a fresh directory so old files cannot mix with
the new series.

```sh
engine=/path/to/blazon-openenroth
base=$(cat patches/openenroth/BASE)
out=$(mktemp -d)
git -C "$engine" format-patch --no-numbered -o "$out" "$base..blazon-pointer"
```

Review the exported files before replacing the numbered patches in this
directory. Keep `BASE` and this README.

The export contains the individual changes and omits merge commits.
Applying the current series with `git am` at `BASE` stops at patch 0028,
where the fork combined the fullscreen view and Blazon's status bar
observations in a merge. To build with the merge resolutions in place,
clone `blazon-pointer` and follow the [MM7 build guide](../../MM7.md#build-the-openenroth-fork).
