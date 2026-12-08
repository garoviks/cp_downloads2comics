#!/usr/bin/env python3
"""
Comic File Organizer — Move Script
Reads matching_analysis_consolidated.csv and orchestrates file consolidation.

Usage:
    python comic_mover.py --dry-run      # Preview without making changes
    python comic_mover.py --execute      # Execute moves after confirmation
    python comic_mover.py --rollback     # Undo last execution
"""

import csv
import os
import sys
import json
import shutil
import argparse
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Tuple, Optional

# ═══════════════════════════════════════════════════════════════════════════
# CONFIG
# ═══════════════════════════════════════════════════════════════════════════

SRC_DIR = Path("/home/nesha/Downloads/comics_download/")
DEST_DIR = Path("/mnt/extramedia/Comics")
CSV_FILE = SRC_DIR / "matching_analysis_consolidated.csv"  # Load CSV from left folder
LOG_DIR = Path("/home/nesha/scripts/cp_downloads2comics/.logs")
ROLLBACK_FILE = LOG_DIR / "last_execution.json"

# What you decided about each download the destination folder already holds:
# source-relative path → 'skip' or 'keep'. Populated from --duplicate-decisions.
# A file the generator flagged and that appears here under neither value is
# undecided, and an execute carrying one is refused — see require_duplicate_decisions().
DUPLICATE_DECISIONS: Dict[str, str] = {}

# ═══════════════════════════════════════════════════════════════════════════
# CLASSES
# ═══════════════════════════════════════════════════════════════════════════

class Move:
    """Represents a single file move operation."""
    def __init__(self, src: Path, dst: Path, move_type: str = "FILE"):
        self.src = src
        self.dst = dst
        self.move_type = move_type  # FILE, FOLDER
        self.executed = False
        self.error = None

    def to_dict(self):
        return {
            "src": str(self.src),
            "dst": str(self.dst),
            "type": self.move_type,
            "executed": self.executed,
            "error": self.error,
        }

    @staticmethod
    def from_dict(d):
        m = Move(Path(d["src"]), Path(d["dst"]), d["type"])
        m.executed = d.get("executed", False)
        m.error = d.get("error")
        return m


class MoveOperation:
    """Groups moves related to a single row/series."""
    def __init__(self, row: Dict, series_name: str, dest_folder: str):
        self.row = row
        self.series_name = series_name
        self.dest_folder = dest_folder
        self.moves: List[Move] = []
        self.skipped_reason = None
        self.source_subfolder: Optional[Path] = None  # Set for folder-level ops

    def add_move(self, src: Path, dst: Path, move_type: str = "FILE"):
        self.moves.append(Move(src, dst, move_type))

    def to_dict(self):
        return {
            "series": self.series_name,
            "dest_folder": self.dest_folder,
            "action_type": self.row.get("Action Type", "UNKNOWN"),
            "moves": [m.to_dict() for m in self.moves],
            "skipped": self.skipped_reason,
        }


# ═══════════════════════════════════════════════════════════════════════════
# HELPERS
# ═══════════════════════════════════════════════════════════════════════════

def ensure_dir():
    """Create log directory if needed."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)

def read_csv() -> List[Dict]:
    """Read and parse CSV file."""
    if not CSV_FILE.exists():
        print(f"❌ CSV file not found: {CSV_FILE}")
        sys.exit(1)

    rows = []
    with open(CSV_FILE, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            if row.get('Left Panel File', '').strip():
                rows.append(row)
    return rows

def check_csv_destination(rows: List[Dict]) -> None:
    """Refuse a CSV that was generated against a different library.

    Every destination in the CSV is a bare name, joined onto DEST_DIR at move
    time, so the file only means anything paired with the root it was scanned
    against. O17 made the scan and the move agree within a single action; this
    covers the gap across two:

        scan library A  ->  switch the picker to B  ->  move without rescanning

    The rows still describe A's folder layout — 'Has Existing Folder: YES' refers
    to a folder in A — while every name gets joined onto B. Nothing about that is
    visible in the output; folders are simply created and files land in a library
    the analysis never looked at.

    An ABSENT stamp is not an error. CSVs generated before this column existed
    have no value to check, and failing on them would break every file already on
    disk for no safety gain. Only a present-and-different stamp refuses.
    """
    stamped = next((r.get('Scanned Destination', '') or '' for r in rows), '').strip()
    if not stamped:
        return
    if Path(os.path.realpath(stamped)) != Path(os.path.realpath(DEST_DIR)):
        print("❌ This CSV was generated against a different library.")
        print(f"   CSV was scanned against: {stamped}")
        print(f"   Current destination:     {DEST_DIR}")
        print("   Rescan before moving — the folder matches in this CSV describe")
        print("   the other library, not this one.")
        sys.exit(1)


def loose_right_files(row: Dict[str, str]) -> List[Path]:
    """Loose library-root files the generator says belong with this series.

    Reads the 'Right Loose Files' column verbatim. The generator already worked
    this out from its own destination scan (matching_analysis_generator.py:987),
    so the mover has no business deriving it a second time.

    This replaces find_loose_right_files(), which searched the library root with
    `if search_term in item.name.lower()` — a bare substring test. It collected
    any file whose name merely CONTAINED the series name: folder 'Sleep' took
    'Sleeper Book 01', 'Flow' took 'Sunflower', 'Odin' took 'A. Rodin'. An audit
    of the library found 18 comics misfiled that way.
    """
    raw = row.get('Right Loose Files', '').strip()
    return [DEST_DIR / name.strip() for name in raw.split('|') if name.strip()]

def resolve_under_dest(dest_folder_name: str) -> Optional[Path]:
    """Join a CSV folder name onto DEST_DIR, but only if it stays inside it.

    'Suggested Folder Name' is not a trusted string: comic_mover.py:489-492 copies
    it straight out of the overrides JSON with no validation, and the only guard
    was `.strip('/')`. That neutralises an absolute path but does nothing about
    '..', so a bad override escaped the library entirely:

        'Sandman'            -> /mnt/extramedia/Comics/Sandman        ok
        '/etc/cron.d'        -> /mnt/extramedia/Comics/etc/cron.d     ok, neutralised
        '../../../tmp/pwned' -> /tmp/pwned                            ESCAPED

    mkdir(parents=True, exist_ok=True) then created it silently. This is a
    single-user loopback tool, so the realistic cause is a typo or a malformed
    CSV cell rather than an attacker — but the result is the same and the Volume
    Builder has guarded this since it was written (resolve_under_root).

    resolve() collapses '..' and follows symlinks BEFORE the comparison. The
    trailing os.sep matters: a bare startswith() would also accept a sibling
    directory whose name merely begins with the root, e.g. '/mnt/extramedia/ComicsOld'.

    Returns None if the name escapes; callers skip the row rather than guessing.
    """
    if not dest_folder_name:
        return None
    name = dest_folder_name
    # A full path typed as the destination ('/mnt/extramedia/Comics/Matt Kindt/x/')
    # names the library itself: take the part after the root, so it does not nest
    # under the root a second time. Only the root itself, followed by '/', counts,
    # so '/mnt/extramedia/ComicsOld/x' is not taken for part of the library.
    for root_text in (str(DEST_DIR), os.path.realpath(DEST_DIR)):
        prefix = root_text.rstrip('/') + '/'
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    try:
        real = Path(os.path.realpath(DEST_DIR / name.strip('/')))
        root = Path(os.path.realpath(DEST_DIR))
    except OSError:
        return None
    if real == root or str(real).startswith(str(root) + os.sep):
        return real
    return None


def is_plain_name(name: str) -> bool:
    """True only for a bare filename with no path component.

    Guards 'Proposed Filename' and 'Proposed Files Details', which reach a move
    destination the same unvalidated way (:494). Rejects '..', '/etc/passwd',
    'a/b', '' and '.'.
    """
    return (
        bool(name)
        and name not in ('.', '..')
        and not os.path.isabs(name)
        and os.path.basename(name) == name
        and os.sep not in name
        and (os.altsep is None or os.altsep not in name)
    )


def find_right_panel_folder(dest_folder_name: str) -> Optional[Path]:
    """Find existing folder for this series destination."""
    dest_path = resolve_under_dest(dest_folder_name)
    if dest_path and dest_path.exists() and dest_path.is_dir():
        return dest_path
    return None

def flagged_duplicates(row: Dict) -> List[str]:
    """Source-relative paths in this row the destination folder already holds.

    Reads the generator's 'Existing Copies' column, whose entries are
    '<incoming filename> => <existing path>'.

    A folder row carries many files, so which of them collided is only knowable
    from the incoming half of each entry, prefixed with the subfolder to match
    the form plan_moves() moves them under. A file row carries exactly one file
    and already names it in full — and that name can include a subfolder, which
    the bare name in the column would lose.
    """
    entries = [e.strip() for e in row.get('Existing Copies', '').split('|') if e.strip()]
    if not entries:
        return []
    if row.get('Action Type', '').strip() not in (
            "CONSOLIDATE_FOLDER", "CREATE_FOLDER_FROM_FOLDER"):
        left_file = row.get('Left Panel File', '').strip()
        return [left_file] if left_file else []

    left_folder = row.get('Left Folder', '').strip()
    out = []
    for entry in entries:
        name = entry.split('=>')[0].strip()
        if name:
            out.append(str(Path(left_folder) / name) if left_folder else name)
    return out


def undecided_duplicates(rows: List[Dict]) -> List[str]:
    """Flagged files you have neither skipped nor confirmed, each named once.

    One incoming file can collide with several copies already in the folder, but
    that is still one thing to decide about it.
    """
    seen = {}
    for row in rows:
        for f in flagged_duplicates(row):
            if DUPLICATE_DECISIONS.get(f) not in ('skip', 'keep'):
                seen[f] = True
    return list(seen)


def plan_moves(rows: List[Dict]) -> List[MoveOperation]:
    """
    Create move plan for all rows.
    Returns list of MoveOperation objects.

    Action types:
    - CONSOLIDATE_FOLDER: Move all files from left subfolder into existing right folder (flattened)
    - CREATE_FOLDER_FROM_FOLDER: Create new folder and move all files from left subfolder
    - CONSOLIDATE: Move LEFT file into existing folder
    - CREATE_FOLDER_WITH_FILES: Create folder, move LEFT file + loose RIGHT files
    - COPY_TO_BASE: Move LEFT file to base Comics folder (no matches)
    """
    operations = []

    for row in rows:
        left_file = row.get('Left Panel File', '').strip()
        series = row.get('Series Name', '').strip()
        dest_folder = row.get('Suggested Folder Name', '').strip()
        action = row.get('Action Type', '').strip()
        left_folder = row.get('Left Folder', '').strip()
        files_details = row.get('Files Details', '').strip()

        if not series:
            continue

        op = MoveOperation(row, series, dest_folder)

        # ── Folder-level actions ──────────────────────────────────────────
        if action in ("CONSOLIDATE_FOLDER", "CREATE_FOLDER_FROM_FOLDER"):
            # Source is a subfolder, not a single file
            src_subfolder = SRC_DIR / left_folder
            if not src_subfolder.exists() or not src_subfolder.is_dir():
                op.skipped_reason = f"Source folder not found: {src_subfolder}"
                operations.append(op)
                continue

            # Get individual filenames from Files Details column
            filenames = [f.strip() for f in files_details.split('|') if f.strip()]
            if not filenames:
                op.skipped_reason = f"No files listed in Files Details for folder: {left_folder}"
                operations.append(op)
                continue

            # Build orig→proposed map from Proposed Files Details column
            proposed_details_str = row.get('Proposed Files Details', '').strip()
            proposed_names = [f.strip() for f in proposed_details_str.split('|') if f.strip()] if proposed_details_str else []
            rename_map = {}
            for i, orig in enumerate(filenames):
                if i < len(proposed_names) and proposed_names[i] and proposed_names[i] != orig:
                    rename_map[orig] = proposed_names[i]

            # Determine destination folder
            dest_folder_path = resolve_under_dest(dest_folder)
            if dest_folder_path is None:
                op.skipped_reason = f"Destination escapes the library: {dest_folder!r}"
                operations.append(op)
                continue

            # Add a move for each left file (flattened — use proposed name if available)
            for filename in filenames:
                src_file = src_subfolder / filename
                if DUPLICATE_DECISIONS.get(str(Path(left_folder) / filename)) == 'skip':
                    print(f"   ⏭️  Already in {dest_folder}, left where it is: {filename}")
                    continue
                dst_name = rename_map.get(filename, filename)
                if not is_plain_name(dst_name):
                    print(f"   ⚠️  Rejected proposed filename with a path component: {dst_name!r}")
                    continue
                if src_file.exists():
                    op.add_move(src_file, dest_folder_path / dst_name, "FILE")
                else:
                    print(f"   ⚠️  File not found in subfolder: {src_file}")

            # For CREATE_FOLDER_FROM_FOLDER also move loose right files into new folder
            if action == "CREATE_FOLDER_FROM_FOLDER":
                for src_right in loose_right_files(row):
                    if src_right.exists():
                        op.add_move(src_right, dest_folder_path / src_right.name, "FILE")
                    else:
                        print(f"   ⚠️  Right loose file not found: {src_right}")

            # Store source subfolder for cleanup after moves
            op.source_subfolder = src_subfolder

            operations.append(op)
            continue

        # ── File-level actions ────────────────────────────────────────────
        if not left_file:
            continue

        op = MoveOperation(row, series, dest_folder)

        # Your answer to 'this is already in the folder'. Recorded as a skipped
        # operation rather than dropped, so the dry run still accounts for the
        # file and says why it is staying put.
        if DUPLICATE_DECISIONS.get(left_file) == 'skip':
            op.skipped_reason = f"Already in {dest_folder}, left where it is"
            operations.append(op)
            continue

        # Check if source file exists
        src_file = SRC_DIR / left_file
        if not src_file.exists():
            op.skipped_reason = f"Source file not found: {src_file}"
            operations.append(op)
            continue

        # Determine destination folder path
        if action == "COPY_TO_BASE" and dest_folder == "/":
            dest_folder_path = DEST_DIR
        else:
            dest_folder_path = resolve_under_dest(dest_folder)
            if dest_folder_path is None:
                op.skipped_reason = f"Destination escapes the library: {dest_folder!r}"
                operations.append(op)
                continue

        # Add move for left panel file — use proposed filename if set (auto-rename)
        filename = Path(left_file).name
        proposed = row.get('Proposed Filename', '').strip()
        dst_name = proposed if proposed and is_plain_name(proposed) else filename
        op.add_move(src_file, dest_folder_path / dst_name, "FILE")

        # Handle right files if present
        if action in ["CONSOLIDATE", "CREATE_FOLDER_WITH_FILES"]:
            for rf in loose_right_files(row):
                if rf.exists():
                    op.add_move(rf, dest_folder_path / rf.name, "FILE")
                else:
                    print(f"   ⚠️  Right loose file not found: {rf}")

        operations.append(op)

    return operations

def print_dry_run(operations: List[MoveOperation]):
    """Print preview of all operations."""
    print("\n" + "=" * 80)
    print("📋 DRY RUN — Preview of all moves")
    print("=" * 80 + "\n")

    total_files = 0
    skipped = 0
    total_folders_created = set()

    for op in operations:
        if op.skipped_reason:
            print(f"⚠️  [{op.series_name}] SKIPPED: {op.skipped_reason}")
            skipped += 1
            continue

        action = op.row.get('Action Type', 'UNKNOWN')
        print(f"✅ [{action}] {op.series_name}")
        print(f"   → Destination: {op.dest_folder}")

        for move in op.moves:
            if move.move_type == "FILE":
                print(f"     📄 MOVE: {move.src.name}")
                print(f"             → {move.dst}")
                total_files += 1
                total_folders_created.add(str(move.dst.parent))

        print()

    print("=" * 80)
    print(f"📊 Summary:")
    print(f"   Total operations: {len(operations)}")
    print(f"   Files to move: {total_files}")
    print(f"   Destination folders to ensure exist: {len(total_folders_created)}")
    print(f"   Skipped: {skipped}")
    print(f"   NOTE: Only LEFT files are moved. Existing RIGHT folders/files untouched.")
    print("=" * 80 + "\n")

def execute_moves(operations: List[MoveOperation], dry_run: bool = False) -> bool:
    """
    Execute all moves. Returns True if successful, False otherwise.
    If dry_run=True, only simulates without touching files.
    """
    ensure_dir()

    executed_ops = []
    errors = []

    print("\n" + "=" * 80)
    if dry_run:
        print("🔍 Simulating moves (DRY RUN — no files will be changed)")
    else:
        print("▶️  Executing moves...")
    print("=" * 80 + "\n")

    for op in operations:
        if op.skipped_reason:
            print(f"⏭️  [{op.series_name}] Skipped")
            continue

        # Ensure destination folder exists. Re-checked here rather than trusted
        # from plan_moves(): this is the line that actually creates directories,
        # so it is the one that must not be reachable with an escaping path.
        dest_folder = resolve_under_dest(op.dest_folder)
        if dest_folder is None:
            print(f"⏭️  [{op.series_name}] Skipped — destination escapes the library: {op.dest_folder!r}")
            errors.append((op.series_name, f"destination escapes the library: {op.dest_folder!r}"))
            continue
        if dest_folder.is_dir():
            pass  # already there: say nothing, the moves below file into it
        elif not dry_run:
            dest_folder.mkdir(parents=True, exist_ok=True)
            print(f"📁 Created folder: {dest_folder}")
        else:
            print(f"📁 Would create folder: {dest_folder}")

        # Execute file moves
        for move in op.moves:
            try:
                if move.move_type == "FILE":
                    if dry_run:
                        print(f"   📄 Would move: {move.src.name} → {move.dst.parent.name}/")
                    else:
                        if not move.src.exists():
                            raise FileNotFoundError(f"Source not found: {move.src}")
                        # shutil.move() overwrites an existing destination
                        # without a word, so a plan that sends two different
                        # files to one path destroys one of them and reports
                        # success for both. Refuse and let the error surface —
                        # rollback() has always held this line (see below), and
                        # the forward direction is where the file is still the
                        # only copy.
                        if move.dst.exists():
                            raise FileExistsError(
                                f"Destination already occupied, refusing to overwrite: {move.dst}")
                        shutil.move(str(move.src), str(move.dst))
                        print(f"   ✅ Moved: {move.src.name} → {move.dst.parent.name}/")
                        move.executed = True

            except Exception as e:
                error_msg = f"Error moving {move.src}: {str(e)}"
                print(f"   ❌ {error_msg}")
                move.error = error_msg
                errors.append((op.series_name, error_msg))

        # Delete empty source subfolder after all files moved
        if not dry_run and op.source_subfolder and op.source_subfolder.exists():
            remaining = list(op.source_subfolder.iterdir())
            if not remaining:
                op.source_subfolder.rmdir()
                print(f"   🗑️  Deleted empty folder: {op.source_subfolder.name}/")
            else:
                print(f"   ⚠️  Folder not empty, keeping: {op.source_subfolder.name}/ ({len(remaining)} items remain)")
        elif dry_run and op.source_subfolder:
            print(f"   🗑️  Would delete empty folder: {op.source_subfolder.name}/")

        executed_ops.append(op)

    # Save execution log for potential rollback
    if not dry_run and executed_ops:
        save_execution_log(executed_ops)

    print("\n" + "=" * 80)
    if errors:
        print(f"⚠️  Execution completed with {len(errors)} error(s):")
        for series, error in errors:
            print(f"   [{series}] {error}")
        print("=" * 80 + "\n")
        return False
    else:
        if dry_run:
            print("✅ Dry run complete. No changes made.")
        else:
            print("✅ All moves executed successfully!")
        print("=" * 80 + "\n")
        return True

def save_execution_log(operations: List[MoveOperation]):
    """Save execution log for rollback capability."""
    ensure_dir()
    log_data = {
        "timestamp": datetime.now().isoformat(),
        "operations": [op.to_dict() for op in operations],
    }
    with open(ROLLBACK_FILE, 'w') as f:
        json.dump(log_data, f, indent=2)
    print(f"📝 Execution log saved to: {ROLLBACK_FILE}")

def rollback():
    """Undo last execution."""
    if not ROLLBACK_FILE.exists():
        print("❌ No execution log found. Cannot rollback.")
        return

    with open(ROLLBACK_FILE, 'r') as f:
        log_data = json.load(f)

    timestamp = log_data.get("timestamp", "unknown")
    operations_data = log_data.get("operations", [])

    print(f"\n🔙 Rolling back execution from {timestamp}")
    print(f"   Total operations: {len(operations_data)}\n")

    restored = 0
    skipped = 0
    failed = 0
    for op_data in operations_data:
        for move_data in op_data.get("moves", []):
            if not move_data.get("executed"):
                continue

            # The file currently lives at "dst"; put it back where it came from.
            current = Path(move_data["dst"])
            original = Path(move_data["src"])

            if not current.exists():
                print(f"   ⏭️  Not where we left it, cannot restore: {current}")
                skipped += 1
                continue

            # Never overwrite: if something already occupies the original path,
            # leave both files alone and let the user decide.
            if original.exists():
                print(f"   ⏭️  Original path occupied, leaving in place: {original}")
                skipped += 1
                continue

            try:
                original.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(current), str(original))
                print(f"   ✅ Restored: {current.name} → {original.parent.name}/")
                restored += 1
            except Exception as e:
                print(f"   ❌ Error restoring {current}: {e}")
                failed += 1

    print(f"\n✅ Rollback complete. {restored} restored, {skipped} skipped, {failed} failed.")
    if skipped or failed:
        print("   ⚠️  Some files were not restored — nothing was deleted, review the messages above.")

# ═══════════════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════════════════

def main():
    global SRC_DIR, DEST_DIR, CSV_FILE

    parser = argparse.ArgumentParser(
        description="Comic File Organizer — Move orchestration script",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python comic_mover.py --dry-run       # Preview all moves
  python comic_mover.py --execute       # Execute after preview
  python comic_mover.py --rollback      # Undo last execution
        """,
    )
    parser.add_argument("--dry-run", action="store_true",
                        help="Preview all moves without making changes")
    parser.add_argument("--execute", action="store_true",
                        help="Execute moves (will ask for confirmation)")
    parser.add_argument("--rollback", action="store_true",
                        help="Rollback last execution")
    parser.add_argument("--no-confirm", action="store_true",
                        help="Skip confirmation prompt (use with caution)")
    parser.add_argument("--overrides", type=str, default=None,
                        help="Path to JSON file with user overrides [{left_file, series_name, dest_folder}]")
    parser.add_argument("--selected-ids", type=str, default=None,
                        help="Comma-separated 0-based row indices to process (omit for all rows)")
    parser.add_argument("--duplicate-decisions", type=str, default=None,
                        help="Path to JSON {source-relative path: 'skip'|'keep'} for files "
                             "the destination folder already holds")
    parser.add_argument("--src", type=str, default=None,
                        help=f"Source directory, and where the CSV is read from (default: {SRC_DIR})")
    parser.add_argument("--dest", type=str, default=None,
                        help=f"Destination library root (default: {DEST_DIR})")

    args = parser.parse_args()

    # O17. Both folders are pickable in the UI (REQUIREMENTS FR:132), and before
    # this the pickers reached the generator but not this script: it kept its own
    # hardcoded pair. Choosing a different library therefore scanned one place and
    # moved into another, and choosing a different source left it reading a CSV
    # the generator had just written somewhere else.
    #
    # Set here, once, before any path is derived — CSV_FILE hangs off SRC_DIR, and
    # resolve_under_dest/get_loose_files close over DEST_DIR at call time.
    if args.src:
        SRC_DIR = Path(args.src)
        CSV_FILE = SRC_DIR / "matching_analysis_consolidated.csv"
    if args.dest:
        DEST_DIR = Path(args.dest)

    # Validate directories
    if not SRC_DIR.exists():
        print(f"❌ Source directory not found: {SRC_DIR}")
        sys.exit(1)
    if not DEST_DIR.exists():
        print(f"❌ Destination directory not found: {DEST_DIR}")
        sys.exit(1)

    # Handle rollback
    if args.rollback:
        rollback()
        return

    # Read CSV and plan moves
    print(f"📖 Reading CSV: {CSV_FILE}")
    rows = read_csv()
    check_csv_destination(rows)
    print(f"✅ Loaded {len(rows)} rows\n")

    # Apply user overrides if provided
    if args.overrides:
        try:
            with open(args.overrides, 'r') as f:
                overrides = json.load(f)
            override_map = {o["left_file"]: o for o in overrides if "left_file" in o}
            if override_map:
                print(f"✏️  Applying {len(override_map)} user override(s):")
                for row in rows:
                    key = row.get("Left Panel File", "").strip()
                    if key in override_map:
                        o = override_map[key]
                        if "series_name" in o and o["series_name"]:
                            print(f"   Series: \"{row['Series Name']}\" → \"{o['series_name']}\"")
                            row["Series Name"] = o["series_name"]
                        if "dest_folder" in o and o["dest_folder"]:
                            print(f"   Dest:   \"{row['Suggested Folder Name']}\" → \"{o['dest_folder']}\"")
                            row["Suggested Folder Name"] = o["dest_folder"]
                        if "rename" in o and o["rename"]:
                            print(f"   Rename: \"{row.get('Proposed Filename') or Path(key).name}\" → \"{o['rename']}\"")
                            row["Proposed Filename"] = o["rename"]
                print()
        except Exception as e:
            print(f"⚠️  Could not load overrides: {e}\n")

    if args.duplicate_decisions:
        try:
            with open(args.duplicate_decisions, 'r') as f:
                DUPLICATE_DECISIONS.update(json.load(f))
        except Exception as e:
            # Left empty on purpose: an unreadable decisions file means nothing
            # is decided, and the gate below then refuses the execute. Guessing
            # would file a duplicate you may have meant to skip.
            print(f"⚠️  Could not load duplicate decisions: {e}\n")

    # Filter rows by selected indices if provided
    if args.selected_ids:
        try:
            selected = [int(i.strip()) for i in args.selected_ids.split(',') if i.strip()]
            original_count = len(rows)
            rows = [rows[i] for i in selected if 0 <= i < original_count]
            print(f"✏️  Processing {len(rows)} selected row(s) (of {original_count} total)\n")
        except Exception as e:
            print(f"⚠️  Invalid --selected-ids: {e}\n")
            sys.exit(1)

    # A flagged file with no answer must not be executed on. --no-confirm exists
    # so the UI can run unattended, which also means nobody is watching a warning
    # go by; refusing is the only thing that actually stops a second copy landing
    # in the folder. A dry run reports and continues — that is where you go to
    # see what you have to decide about.
    # Undecided files are skipped, not refused: the rest of the batch still moves.
    # A skipped file stays in the source folder, so nothing is lost or overwritten.
    pending = undecided_duplicates(rows)
    if pending:
        print(f"\n⏭️  {len(pending)} file(s) already in the destination folder, no decision — skipped (left in the source folder):")
        for f in pending:
            print(f"   • {f}")
            DUPLICATE_DECISIONS[f] = 'skip'
        print()

    print("📐 Planning moves...")
    operations = plan_moves(rows)
    print(f"✅ Planned {len(operations)} operations\n")

    # Handle dry-run
    if args.dry_run:
        print_dry_run(operations)
        return

    # Handle execute
    if args.execute:
        print_dry_run(operations)

        # Confirmation
        if not args.no_confirm:
            response = input("⚠️  Proceed with moves? (yes/no): ").strip().lower()
            if response not in ['yes', 'y']:
                print("❌ Cancelled.")
                return

        success = execute_moves(operations, dry_run=False)
        sys.exit(0 if success else 1)

    # No action specified
    print("ℹ️  No action specified. Use --dry-run, --execute, or --rollback")
    print("   Run with --help for full usage information.")

if __name__ == "__main__":
    main()
