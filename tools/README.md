# Stratagem data updater

This script keeps the Stratagem Deck data current by reading the stratagem pages on [helldivers.wiki.gg](https://helldivers.wiki.gg/wiki/Stratagems). It lives in `tools/`, inside the repository.

## What it does

- Finds stratagems that are on the wiki but missing from the app, whether they appear in the table, the navbox or only in the category.
- Adds them to `stratagems.json` with their code and short name.
- Moves stratagems when the wiki reclassifies them, and creates the category if it is new.
- Fixes codes that have changed.
- Downloads missing SVGs into `Resources/Raw/icons`.
- Notices when the wiki replaces an SVG by comparing the hash in the URL, then downloads it again.
- Updates the stratagem count in the root `README.md`.
- Reports pages that do not have a code or SVG yet, so upcoming stratagems show up before release.
- Reports pages whose category is not mapped yet instead of ignoring them.
- Warns about stratagems that are in the app but no longer on the wiki. It does not delete anything.

It uses only the Python standard library, so there is nothing to install.

## During a build

`StratagemDeck.Mobile` runs `update-stratagems-build.cmd` before it compiles, whether you build one target framework or all of them. If the wiki is unreachable, the build continues with the data it already has.

- Skip the update with `dotnet build ... -p:SkipStratagemUpdate=true`.
- Updates are throttled to one every two minutes, so a multi-target build does not run the script once per target framework.
- New icons are added to `MauiAsset` after the update, so they make it into the APK from that same build.

## Manual use

```powershell
# Apply changes
python tools\stratagem_updater.py

# Check only. Writes nothing and exits with 2 when something is pending.
python tools\stratagem_updater.py --check

# Download every icon again
python tools\stratagem_updater.py --refresh-icons

# Point it at another checkout
python tools\stratagem_updater.py --repo "D:\path\Helldivers2StratagemDeck"
```

You can also double-click `update-stratagems.bat`.

## Scheduling it

On Windows Task Scheduler, create a task that runs `update-stratagems.bat` as often as you like. The script does not commit anything, so the changes stay in the working tree for you to review.

## State file

`icon_sources.json` stores the URL each icon came from and the wiki pages the script already checked that are not stratagems. You do not need to edit it. It lets the script notice when the wiki replaces an SVG and keeps it from fetching the same non-stratagem pages on every run.
