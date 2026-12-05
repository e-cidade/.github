import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "sync_mirror.py"

spec = importlib.util.spec_from_file_location("sync_mirror", SCRIPT)
sync_mirror = importlib.util.module_from_spec(spec)
assert spec.loader
sys.path.insert(0, str(ROOT / "scripts"))
sys.modules[spec.name] = sync_mirror
spec.loader.exec_module(sync_mirror)


def git(*args, cwd=None):
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        text=True,
        capture_output=True,
    )
    if result.returncode:
        raise AssertionError(result.stderr)
    return result.stdout.strip()


class SyncMirrorUnitTest(unittest.TestCase):
    def test_parse_ls_remote(self):
        heads, tags = sync_mirror.parse_ls_remote(
            "a\trefs/heads/master\n"
            "b\trefs/heads/stable\n"
            "c\trefs/tags/v1\n"
            "d\trefs/tags/v1^{}\n"
        )
        self.assertEqual(heads, {"master": "a", "stable": "b"})
        self.assertEqual(tags, {"v1": "c"})

    def test_fingerprint_is_stable_for_ordering(self):
        one = sync_mirror.RemoteState(
            default_branch="master",
            heads={"b": "2", "a": "1"},
            tags={"v2": "4", "v1": "3"},
        )
        two = sync_mirror.RemoteState(
            default_branch="master",
            heads={"a": "1", "b": "2"},
            tags={"v1": "3", "v2": "4"},
        )
        self.assertEqual(one.fingerprint, two.fingerprint)

    def test_strip_workflows_preserves_other_github_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            workflows = repo / ".github" / "workflows"
            workflows.mkdir(parents=True)
            (workflows / "ci.yml").write_text("name: CI\n")
            (repo / ".github" / "CODEOWNERS").write_text("* @example\n")

            removed = sync_mirror.strip_upstream_workflows(repo)

            self.assertEqual(removed, [".github/workflows/ci.yml"])
            self.assertFalse(workflows.exists())
            self.assertTrue((repo / ".github/CODEOWNERS").exists())

    def test_restore_local_workflows_uses_destination_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git("init", cwd=repo)
            git("config", "user.name", "Test", cwd=repo)
            git("config", "user.email", "test@example.com", cwd=repo)
            git("config", "commit.gpgsign", "false", cwd=repo)
            workflows = repo / ".github" / "workflows"
            workflows.mkdir(parents=True)
            (workflows / "local.yml").write_text("name: trusted local CI\n")
            (workflows / "deleted.yml").write_text("name: another local CI\n")
            git("add", ".", cwd=repo)
            git("commit", "-m", "destination", cwd=repo)
            destination = git("rev-parse", "HEAD", cwd=repo)
            (workflows / "local.yml").write_text("name: untrusted change\n")
            (workflows / "deleted.yml").unlink()
            (workflows / "external.yml").write_text("name: untrusted upstream CI\n")
            git("add", "-A", cwd=repo)
            git("commit", "-m", "merged upstream", cwd=repo)

            sync_mirror.restore_local_workflows(repo, destination)

            self.assertEqual((workflows / "local.yml").read_text(), "name: trusted local CI\n")
            self.assertEqual((workflows / "deleted.yml").read_text(), "name: another local CI\n")
            self.assertFalse((workflows / "external.yml").exists())

    def test_dco_exempts_upstream_and_merge_but_requires_local_author(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git("init", "-b", "main", cwd=repo)
            git("config", "user.name", "Test Author", cwd=repo)
            git("config", "user.email", "author@example.com", cwd=repo)
            git("config", "commit.gpgsign", "false", cwd=repo)
            git("commit", "--allow-empty", "-m", "base", cwd=repo)
            base = git("rev-parse", "HEAD", cwd=repo)
            git("switch", "-c", "original-upstream", cwd=repo)
            git("commit", "--allow-empty", "-m", "unsigned upstream", cwd=repo)
            upstream = git("rev-parse", "HEAD", cwd=repo)
            git("switch", "main", cwd=repo)
            git("merge", "--no-ff", "--no-edit", upstream, cwd=repo)
            git("commit", "--allow-empty", "-s", "-m", "signed overlay", cwd=repo)
            self.assertEqual(sync_mirror.verify_local_dco(repo, base, "HEAD", upstream), 1)

            # A branch named upstream is not proof of original provenance.
            git("commit", "--allow-empty", "-m", "unsigned local", cwd=repo)
            unsigned = git("rev-parse", "HEAD", cwd=repo)
            git("branch", "upstream/fake", unsigned, cwd=repo)
            with self.assertRaisesRegex(sync_mirror.SyncError, unsigned):
                sync_mirror.verify_local_dco(repo, base, "HEAD", upstream)

    def test_dco_rejects_wrong_author_and_non_trailer(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git("init", cwd=repo)
            git("config", "user.name", "Test Author", cwd=repo)
            git("config", "user.email", "author@example.com", cwd=repo)
            git("config", "commit.gpgsign", "false", cwd=repo)
            git("commit", "--allow-empty", "-m", "base", cwd=repo)
            base = git("rev-parse", "HEAD", cwd=repo)
            for message in (
                "wrong author\n\nSigned-off-by: Someone <other@example.com>",
                "fake trailer\n\nSigned-off-by: Test Author <author@example.com>\n\nNot a trailer",
            ):
                git("commit", "--allow-empty", "-m", message, cwd=repo)
                with self.assertRaisesRegex(sync_mirror.SyncError, "missing author DCO"):
                    sync_mirror.verify_local_dco(repo, base, "HEAD", base)
                git("reset", "--hard", base, cwd=repo)

    def test_upstream_refs_are_published_despite_local_merge_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            source.mkdir()
            git("init", "-b", "master", cwd=source)
            for key, value in (("user.name", "Test"), ("user.email", "test@example.com"),
                               ("commit.gpgsign", "false")):
                git("config", key, value, cwd=source)
            (source / "app.php").write_text("base\n")
            git("add", "app.php", cwd=source)
            git("commit", "-m", "base", cwd=source)
            base = git("rev-parse", "HEAD", cwd=source)
            local = root / "local"
            git("clone", str(source), str(local))
            git("branch", "-m", "main", cwd=local)
            git("config", "user.name", "Test", cwd=local)
            git("config", "user.email", "test@example.com", cwd=local)
            git("config", "commit.gpgsign", "false", cwd=local)
            (local / "app.php").write_text("local\n")
            git("commit", "-am", "local adaptation", cwd=local)
            local_head = git("rev-parse", "HEAD", cwd=local)
            destination = root / "destination.git"
            git("clone", "--bare", str(local), str(destination))
            git("update-ref", "refs/heads/upstream/master", base, cwd=destination)
            (source / "app.php").write_text("upstream\n")
            git("commit", "-am", "vendor change", cwd=source)
            source_head = git("rev-parse", "HEAD", cwd=source)
            git("tag", "v2", cwd=source)
            state = sync_mirror.RemoteState("master", {"master": source_head}, {"v2": source_head})
            mirror = {"id": "test", "source": "source", "destination": "destination",
                      "destination_branch": "main", "strip_upstream_workflows": True}
            workdir = root / "work"
            workdir.mkdir()
            with mock.patch.object(sync_mirror, "authenticated_repo_url",
                                   side_effect=lambda name, token: str(source if name == "source" else destination)):
                self.assertFalse(sync_mirror.upstream_refs_match("destination", state, None))
                with self.assertRaisesRegex(sync_mirror.SyncError, "merge conflicts"):
                    sync_mirror.update(mirror, state, config=root / "unused",
                                       templates=root / "unused", token=None,
                                       workdir=workdir, dry_run=False)
                self.assertTrue(sync_mirror.upstream_refs_match("destination", state, None))
            self.assertEqual(git("rev-parse", "main", cwd=destination), local_head)
            self.assertEqual(git("rev-parse", "upstream/master", cwd=destination), source_head)
            self.assertEqual(git("rev-parse", "refs/tags/upstream/v2", cwd=destination), source_head)

    def test_fetched_refs_reject_source_race(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git("init", cwd=repo)
            git("config", "user.name", "Test", cwd=repo)
            git("config", "user.email", "test@example.com", cwd=repo)
            git("config", "commit.gpgsign", "false", cwd=repo)
            git("commit", "--allow-empty", "-m", "source", cwd=repo)
            commit = git("rev-parse", "HEAD", cwd=repo)
            git("update-ref", "refs/remotes/upstream/master", commit, cwd=repo)
            sync_mirror.verify_fetched_refs(repo, sync_mirror.RemoteState("master", {"master": commit}, {}))
            with self.assertRaisesRegex(sync_mirror.SyncError, "upstream changed during fetch"):
                sync_mirror.verify_fetched_refs(repo, sync_mirror.RemoteState("master", {"master": "0"*40}, {}))

    def test_marker_state_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            marker = target / ".github" / "ecidade-mirror.json"
            marker.parent.mkdir(parents=True)
            marker.write_text(
                json.dumps(
                    {
                        "schema": 1,
                        "mirror": "dbseller",
                        "source": "DBSeller/e-cidade",
                    }
                )
            )
            state = sync_mirror.RemoteState(
                default_branch="master",
                heads={"master": "abc"},
                tags={},
            )
            sync_mirror.write_sync_state(target, state)
            self.assertTrue(sync_mirror.marker_matches_state(target, state))

    def test_local_git_history_can_receive_overlay_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            git("init", cwd=repo)
            git("config", "user.name", "Test", cwd=repo)
            git("config", "user.email", "test@example.com", cwd=repo)
            (repo / "README.md").write_text("# Upstream\n")
            git("add", "README.md", cwd=repo)
            git("commit", "-m", "upstream", cwd=repo)
            upstream_sha = git("rev-parse", "HEAD", cwd=repo)

            (repo / "CONTRIBUTING.md").write_text("local\n")
            committed = sync_mirror.commit_if_needed(
                repo,
                "chore: apply overlay",
            )
            self.assertTrue(committed)
            parent = git("rev-parse", "HEAD^", cwd=repo)
            self.assertEqual(parent, upstream_sha)


if __name__ == "__main__":
    unittest.main()

class SyncMirrorSecurityTest(unittest.TestCase):
    def test_authenticated_url_never_contains_token(self):
        url = sync_mirror.authenticated_repo_url(
            "e-cidade/e-cidade-DBSeller",
            "super-secret-token",
        )
        self.assertEqual(
            url,
            "https://github.com/e-cidade/e-cidade-DBSeller.git",
        )
        self.assertNotIn("super-secret-token", url)
