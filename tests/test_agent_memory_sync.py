from tools.agent_memory_sync import memory_entries, routed_rules_entries, rules_entries


def test_rules_split_into_sections_with_critical_rules_separately():
    text = "# T\n## 1. Critical\n### 1.1 One\nalpha\n### 1.2 Two\nbeta\n## 2. General\n### 2.1 X\ngamma\n"
    entries = rules_entries(text)
    assert set(entries) == {"rules:1.1", "rules:1.2", "rules:2"}
    assert "alpha" in entries["rules:1.1"] and "beta" not in entries["rules:1.1"]
    assert "gamma" in entries["rules:2"] and "the file on disk wins" in entries["rules:2"]


def test_memories_drop_frontmatter_and_the_index(tmp_path):
    (tmp_path / "MEMORY.md").write_text("- index")
    (tmp_path / "feedback_x.md").write_text("---\nname: x\n---\n\nThe fact.\n")
    entries = memory_entries(tmp_path)
    assert list(entries) == ["memory:feedback_x"]
    assert "The fact." in entries["memory:feedback_x"] and "name: x" not in entries["memory:feedback_x"]


def test_routed_rules_index_uses_owning_file_and_ignores_fenced_headings(tmp_path):
    (tmp_path / "rules.md").write_text("# Root\n\n## Read first\n[Core](core/rules.md)\n")
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "rules.md").write_text(
        "# Core\n\n## Ownership\nUse the owner.\n```python\n## Example\n```\n"
        "\n### Cleanup\nRelease the resource.\n"
    )

    entries = routed_rules_entries(tmp_path)

    assert "Use the owner." in entries["rules:core/rules.md:ownership"]
    assert "Release the resource." in entries["rules:core/rules.md:cleanup"]
    assert "rules:core/rules.md:example" not in entries
    assert "relocated" in entries["rules:1.10"]
