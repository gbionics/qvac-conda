import copy
import importlib.util
from pathlib import Path
import unittest
from unittest import mock

spec = importlib.util.spec_from_file_location("update", Path(__file__).resolve().parents[1] / "scripts/update_prebuilt.py")
update = importlib.util.module_from_spec(spec)
spec.loader.exec_module(update)


def release(version="0.24.0"):
    names = [f"tetherto_qvac_sdk-{version}-py3-none-{tag}.whl" for tag in (
        "manylinux_2_35_x86_64", "manylinux_2_35_aarch64", "macosx_13_0_arm64", "win_amd64"
    )]
    return {
        "tag_name": f"sdk-v{version}", "draft": False, "prerelease": False,
        "assets": [{"name": name, "digest": "sha256:" + "a" * 64,
                    "browser_download_url": f"https://github.com/tetherto/qvac/releases/download/sdk-v{version}/{name}"} for name in names],
    }


def fake_sha256(url):
    return "b" * 64 if url.endswith("/LICENSE") else "c" * 64


class UpdateTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(update, "url_sha256", side_effect=fake_sha256)
        self.url_sha256 = patcher.start()
        self.addCleanup(patcher.stop)

    def test_selects_highest_stable_sdk_without_downgrading(self):
        draft = {**release("10.0.0"), "draft": True}
        pre = {**release("11.0.0"), "prerelease": True}
        other = {**release("12.0.0"), "tag_name": "other-v12.0.0"}
        items = [release("0.9.0"), release("0.24.0"), draft, pre, other]
        self.assertEqual(update.latest_release(items, "0.23.0")["tag_name"], "sdk-v0.24.0")
        self.assertIsNone(update.latest_release(items, "0.24.0"))
        self.assertIsNone(update.latest_release(items, "0.25.0"))

    def test_atomic_update_includes_os_floor_and_resets_build(self):
        original = update.RECIPE.read_text().replace("build_number: 0", "build_number: 7")
        candidate = update.updated_recipe(original, release())
        self.assertIn('minimum_osx: "13.0"', candidate)
        self.assertIn('minimum_glibc: "2.35"', candidate)
        self.assertIn("build_number: 0", candidate)
        self.assertNotIn("0.23.0", candidate)
        self.assertEqual(candidate.split("  # END RELEASE")[1], original.split("  # END RELEASE")[1])

    def test_legal_file_hashes_follow_the_release_tag(self):
        candidate = update.updated_recipe(update.RECIPE.read_text(), release("9.9.9"))
        self.assertIn(f'sha256_license: "{"b" * 64}"', candidate)
        self.assertIn(f'sha256_notice: "{"c" * 64}"', candidate)
        urls = {call.args[0] for call in self.url_sha256.call_args_list}
        self.assertEqual(urls, {
            "https://raw.githubusercontent.com/tetherto/qvac/sdk-v9.9.9/packages/inference/LICENSE",
            "https://raw.githubusercontent.com/tetherto/qvac/sdk-v9.9.9/packages/inference/NOTICE",
        })

    def test_reports_only_changed_legal_files(self):
        original = update.RECIPE.read_text()
        current = dict(update.re.findall(r'^  (sha256_(?:license|notice)): "([0-9a-f]{64})"$', original, update.re.M))
        self.assertEqual(set(current), {"sha256_license", "sha256_notice"})
        with mock.patch.object(update, "url_sha256",
                               side_effect=lambda url: current["sha256_license"] if url.endswith("/LICENSE") else "c" * 64):
            candidate = update.updated_recipe(original, release("9.9.9"))
        changes = update.legal_changes(original, candidate)
        self.assertNotIn("LICENSE", changes)
        self.assertIn("`packages/inference/NOTICE` changed upstream", changes)
        version = update.re.search(r'^  version: "([^"]+)"$', original, update.re.M)[1]
        self.assertIn(f"/compare/sdk-v{version}...sdk-v9.9.9#diff-", changes)
        self.assertEqual(update.legal_changes(candidate, candidate), "")

    def test_missing_or_duplicate_platform_fails(self):
        for duplicate in [False, True]:
            item = release()
            if duplicate:
                item["assets"].append(copy.deepcopy(item["assets"][0]))
            else:
                item["assets"].pop()
            with self.assertRaises(ValueError):
                update.updated_recipe(update.RECIPE.read_text(), item)

    def test_unexpected_asset_url_fails(self):
        item = release()
        item["assets"][0]["browser_download_url"] = "https://example.com/untrusted.whl"
        with self.assertRaises(ValueError):
            update.release_context(item)

    def test_mismatched_linux_minimum_fails(self):
        item = release()
        asset = item["assets"][1]
        for key in ["name", "browser_download_url"]:
            asset[key] = asset[key].replace("manylinux_2_35", "manylinux_2_36")
        with self.assertRaises(ValueError):
            update.release_context(item)


if __name__ == "__main__":
    unittest.main()
