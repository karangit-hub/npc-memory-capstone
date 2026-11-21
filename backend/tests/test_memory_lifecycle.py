import asyncio
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import main
import memory_store
from memory_lifecycle import (
    LifecycleError, change_memory, expire_memories, initialize_lifecycle,
    inspect_lifecycle, personal_claim,
)
from memory_store import (
    DEFAULT_DB_PATH, get_chat_context_with_summary, get_recent_messages,
    get_relevant_memories, init_db, inspect_chat_context, save_conversation,
)
from reply_safety import evidence_statements, safe_memory_reply
from summarizer import summarize_pair
from summary_store import get_summary, init_summary_schema, prepare_summary_batch, publish_summary_batch, summary_context


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "lifecycle.sqlite3"
        init_db(self.db)

    def save(self, text, reply="Acknowledged.", player="karan", npc="Arthur"):
        save_conversation(player, npc, text, reply, self.db)
        with closing(sqlite3.connect(self.db)) as connection:
            return connection.execute("SELECT MAX(id) FROM messages WHERE role='user'").fetchone()[0]

    def age(self):
        for index in range(6):
            self.save(f"Clouds {index}")

    def init(self):
        return initialize_lifecycle("karan", "Arthur", self.db)

    def change(self, source, action, **kwargs):
        return change_memory("karan", "Arthur", source, action, self.db, **kwargs)

    def inspect(self):
        return inspect_lifecycle("karan", "Arthur", self.db)

    def context(self, query="What is my favorite weapon?", enabled=True):
        return get_chat_context_with_summary("karan", "Arthur", query, self.db, include_summary=enabled)

    def data(self):
        with closing(sqlite3.connect(self.db)) as connection:
            tables = [r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            return {table: connection.execute(f'SELECT * FROM "{table}" ORDER BY 1,2,3').fetchall()
                    for table in tables if table != "sqlite_sequence"}

    def summary(self):
        init_summary_schema(self.db)
        batch = prepare_summary_batch("karan", "Arthur", self.db)
        return publish_summary_batch(batch, [{"message_id": s["message_id"], "category": "preference"}
                                             for s in batch["sources"]], "qwen3:8b", self.db)

    def test_legacy_context_and_inspection_never_initialize_metadata(self):
        self.save("I prefer tea.")
        before = self.db.read_bytes()
        self.assertTrue(self.context()[0])
        self.assertFalse(self.inspect()["enabled"])
        self.assertEqual(before, self.db.read_bytes())

    def test_additive_initialization_preserves_sources_and_saved_summary_rows(self):
        self.save("My favorite weapon is a silver spear.")
        self.age()
        self.summary()
        before = self.data()
        self.init()
        after = self.data()
        for table in ["messages", "memory_summary_entries", "memory_summary_state"]:
            self.assertEqual(before[table], after[table])
        self.assertIn("memory_lifecycle", after)
        self.assertIn("memory_lifecycle_events", after)

    def test_active_source_is_available_through_all_applicable_paths(self):
        fact = "My favorite weapon is a silver spear."
        self.save(fact)
        self.age()
        self.summary()
        self.init()
        self.assertEqual(get_relevant_memories("karan", "Arthur", "favorite weapon", self.db)[0]["message_id"], 1)
        self.assertIn(fact, json.dumps(self.context()))
        self.assertTrue(self.inspect()["entries"][0]["available_for_context"])

    def test_suppression_filters_keyword_summary_and_reply_evidence_without_deletion(self):
        fact = "My favorite weapon is a silver spear."
        self.save(fact, "Your weapon is a silver spear.")
        self.age()
        self.summary()
        self.init()
        before = self.data()
        self.change(1, "suppress")
        context = self.context()
        self.assertNotIn("silver spear", json.dumps(context))
        self.assertEqual(get_relevant_memories("karan", "Arthur", "favorite weapon", self.db), [])
        self.assertIsNone(summary_context(get_summary("karan", "Arthur", self.db)))
        statements = evidence_statements(*context)
        self.assertEqual(safe_memory_reply("A guess.", "What do you remember about me?", statements),
                         "I don't have that information in the available context.")
        after = self.data()
        for table in ["messages", "memory_summary_entries", "memory_summary_state"]:
            self.assertEqual(before[table], after[table])

    def test_recent_suppression_also_withholds_later_assistant_echoes(self):
        self.init()
        source = self.save("I prefer tea.", "You prefer tea.")
        self.save("Hello", "You prefer tea, traveler.")
        self.change(source, "suppress")
        recent = get_recent_messages("karan", "Arthur", db_path=self.db)
        self.assertEqual(recent, [{"role": "user", "content": "Hello"}])
        self.assertTrue(self.inspect()["assistant_history_withheld"])

    def test_restore_reenables_recent_keyword_summary_and_assistant_history(self):
        self.save("My favorite weapon is a silver spear.")
        self.age()
        self.summary()
        self.init()
        original = self.context()
        self.change(1, "suppress")
        self.change(1, "restore")
        self.assertEqual(self.context(), original)
        self.assertFalse(self.inspect()["assistant_history_withheld"])

    def test_player_npc_and_case_isolation(self):
        for player, npc in [("karan", "Arthur"), ("rajan", "Arthur"), ("karan", "arthur"), ("Karan", "Arthur")]:
            self.save("I prefer tea.", player=player, npc=npc)
        self.init()
        self.change(1, "suppress")
        for player, npc in [("rajan", "Arthur"), ("karan", "arthur"), ("Karan", "Arthur")]:
            self.assertIn("tea", json.dumps(get_recent_messages(player, npc, db_path=self.db)))
            self.assertEqual(inspect_lifecycle(player, npc, self.db)["events"], [])
            with self.assertRaises(LifecycleError):
                change_memory(player, npc, 1, "suppress", self.db)

    def test_protected_state_persists_and_allows_deliberate_suppression(self):
        self.save("I prefer tea.")
        self.init()
        self.change(1, "protect")
        self.change(1, "suppress")
        self.change(1, "restore")
        row = self.inspect()["entries"][0]
        self.assertTrue(row["protected"])
        self.assertEqual(row["state"], "active")
        self.change(1, "unprotect")
        self.assertFalse(self.inspect()["entries"][0]["protected"])

    def test_expiry_requires_explicit_age_and_candidate_ids(self):
        self.save("Clouds overhead.")
        self.init()
        before = self.data()
        self.assertEqual(expire_memories("karan", "Arthur", self.db)["status"], "disabled")
        self.assertEqual(expire_memories("karan", "Arthur", self.db, older_than_days=1)["status"], "disabled")
        self.assertEqual(before, self.data())

    def test_opt_in_expiry_skips_protected_and_personal_facts(self):
        self.save("Clouds overhead.")
        self.save("Bright sunrise.")
        self.save("My sister's name is Mira.")
        self.init()
        self.change(1, "protect")
        future = datetime.now(timezone.utc) + timedelta(days=10)
        result = expire_memories("karan", "Arthur", self.db, older_than_days=1, source_ids=[1, 3, 5], now=future)
        self.assertEqual(result["suppressed_source_ids"], [3])
        repeat = expire_memories("karan", "Arthur", self.db, older_than_days=1, source_ids=[1, 3, 5], now=future)
        self.assertEqual(repeat["status"], "noop")

    def test_expiry_invalid_candidate_rolls_back_prior_changes(self):
        self.save("Clouds overhead.")
        self.init()
        before = self.data()
        with self.assertRaises(LifecycleError):
            expire_memories("karan", "Arthur", self.db, older_than_days=1, source_ids=[1, 999],
                            now=datetime.now(timezone.utc) + timedelta(days=10))
        self.assertEqual(before, self.data())

    def test_explicit_now_correction_supersedes_old_preference_and_preserves_link(self):
        self.init()
        self.save("My favorite weapon is a silver spear.")
        new_id = self.save("My favorite weapon is now an axe.")
        archive = self.inspect()["entries"]
        self.assertEqual(archive[0]["state"], "superseded")
        self.assertEqual(archive[0]["superseded_by_id"], new_id)
        context = self.context()
        self.assertNotIn("silver spear", json.dumps(context))
        self.assertIn("axe", json.dumps(context))
        answer = safe_memory_reply("A wrong guess.", "What is my favorite weapon?", evidence_statements(*context))
        self.assertIn("now an axe", answer)
        self.assertNotIn("never", answer)

    def test_ordinary_conflicting_claims_remain_active_and_unresolved(self):
        self.init()
        claims = ["My favorite weapon is a silver spear.", "My favorite weapon is an axe."]
        for claim in claims:
            self.save(claim)
        self.assertTrue(all(e["state"] == "active" for e in self.inspect()["entries"]))
        answer = safe_memory_reply("Perhaps you like both.", "What is my favorite weapon?", evidence_statements(*self.context()))
        self.assertIn("I'm not sure which is current", answer)
        for claim in claims:
            self.assertIn(claim, answer)

    def test_current_turn_explicit_correction_is_not_treated_as_ambiguous_conflict(self):
        question = "My favorite weapon is now an axe."
        answer = safe_memory_reply("Perhaps both.", question, ["My favorite weapon is a silver spear."])
        self.assertEqual(answer, f'Your current statement is: “{question}”')

    def test_latest_explicit_correction_controls_reply_guard(self):
        claims = ["My favorite color is now violet.", "My favorite color is now green."]
        answer = safe_memory_reply("A guess.", "What is my favorite color?", claims)
        self.assertIn("now green", answer)
        self.assertNotIn("violet", answer)
        claims.append("Correction: my favorite color is amber.")
        self.assertEqual(safe_memory_reply("Your favorite color is amber.", "What is my favorite color?", claims),
                         "Your favorite color is amber.")

    def test_correction_then_later_unmarked_conflict_still_requests_clarification(self):
        self.init()
        for claim in ["My favorite weapon is a spear.", "My favorite weapon is now an axe.", "My favorite weapon is a staff."]:
            self.save(claim)
        answer = safe_memory_reply("Axe.", "What is my favorite weapon?", evidence_statements(*self.context()))
        self.assertIn("I'm not sure which is current", answer)

    def test_initialization_recognizes_existing_corrections_and_is_repeatable(self):
        self.save("My favorite weapon is a spear.")
        self.save("Correction: my favorite weapon is an axe.")
        self.init()
        self.assertEqual(self.inspect()["entries"][0]["superseded_by_id"], 3)
        before = self.data()
        self.assertEqual(self.init()["status"], "noop")
        self.assertEqual(before, self.data())

    def test_correction_chains_and_restore_preserve_supersession(self):
        self.init()
        for text in ["My favorite color is amber.", "My favorite color is now violet.", "My favorite color is now green."]:
            self.save(text)
        archive = self.inspect()["entries"]
        self.assertEqual([r["superseded_by_id"] for r in archive], [3, 5, None])
        self.change(1, "suppress")
        result = self.change(1, "restore")
        self.assertEqual(result["state"], "superseded")
        self.assertNotIn("amber", json.dumps(self.context("favorite color")))

    def test_questions_hypotheticals_and_complex_values_do_not_supersede(self):
        self.init()
        self.save("My favorite weapon is a spear.")
        for text in ["Is my favorite weapon now an axe?", "If my favorite weapon is now an axe, can you remember?",
                     "My favorite weapon is now an axe or a bow."]:
            self.save(text)
        self.assertEqual(self.inspect()["entries"][0]["state"], "active")

    def test_repeat_operations_do_not_append_audit_events(self):
        self.save("I prefer tea.")
        self.init()
        for operation in ["suppress", "restore", "protect", "unprotect"]:
            self.change(1, operation)
            before = self.data()
            self.assertEqual(self.change(1, operation)["status"], "noop")
            self.assertEqual(before, self.data())

    def test_invalid_ids_roles_operations_and_replacement_roll_back(self):
        self.save("I prefer tea.")
        self.init()
        before = self.data()
        for source, operation, kwargs in [(0, "suppress", {}), (2, "suppress", {}),
                                          (999, "suppress", {}), (1, "delete", {}),
                                          (1, "supersede", {"replacement_id": 1}),
                                          (1, "protect", {"reason": ""})]:
            with self.subTest(source=source, operation=operation):
                with self.assertRaises(LifecycleError):
                    self.change(source, operation, **kwargs)
                self.assertEqual(before, self.data())

    def test_original_and_existing_demo_paths_refused_before_sqlite_open(self):
        demo = DEFAULT_DB_PATH.parent.parent.parent / "npc-memory-browser-demo" / "demo.sqlite3"
        for path in [DEFAULT_DB_PATH, demo]:
            with patch("memory_lifecycle.sqlite3.connect") as connect:
                with self.assertRaisesRegex(LifecycleError, "protected"):
                    initialize_lifecycle("karan", "Arthur", path)
                connect.assert_not_called()

    def test_missing_audit_path_is_not_created(self):
        missing = self.db.with_name("missing.sqlite3")
        with self.assertRaises(sqlite3.OperationalError):
            inspect_lifecycle("karan", "Arthur", missing)
        self.assertFalse(missing.exists())

    def test_metadata_source_change_fails_closed(self):
        self.save("I prefer tea.")
        self.init()
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute("UPDATE messages SET content='A different source' WHERE id=1")
        with self.assertRaisesRegex(LifecycleError, "failed validation"):
            self.context()

    def test_normalized_duplicate_sources_cannot_reintroduce_hidden_fact(self):
        self.init()
        self.save("I prefer tea.")
        self.save("I PREFER  tea.")
        self.change(1, "suppress")
        self.assertNotIn("tea", json.dumps(self.context("tea")).lower())
        self.assertFalse(self.inspect()["entries"][1]["available_for_context"])
        self.change(3, "suppress")
        self.change(1, "restore")
        self.assertFalse(self.inspect()["entries"][0]["available_for_context"])

    def test_save_and_automatic_correction_roll_back_together_on_sql_error(self):
        self.init()
        self.save("My favorite weapon is a spear.")
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute("CREATE TRIGGER reject_correction BEFORE INSERT ON memory_lifecycle_events "
                               "WHEN NEW.action='supersede' BEGIN SELECT RAISE(ABORT,'test refusal'); END")
        before = self.data()
        with self.assertRaises(sqlite3.IntegrityError):
            self.save("My favorite weapon is now an axe.")
        self.assertEqual(before, self.data())

    def test_policy_reads_share_snapshot_with_concurrent_suppression(self):
        self.save("My favorite weapon is a silver spear.")
        self.age()
        self.summary()
        self.init()
        with closing(sqlite3.connect(self.db)) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
        original = memory_store._get_recent_messages

        def read_then_suppress(connection, player, npc, limit):
            recent = original(connection, player, npc, limit)
            self.change(1, "suppress")
            return recent

        with patch.object(memory_store, "_get_recent_messages", side_effect=read_then_suppress):
            snapshot = self.context()
        self.assertIn("silver spear", json.dumps(snapshot))
        self.assertNotIn("silver spear", json.dumps(self.context()))

    def test_subprocess_restart_preserves_policy_and_filters_context(self):
        self.save("I prefer tea.")
        self.init()
        self.change(1, "suppress")
        code = ("import json,sys;from memory_lifecycle import inspect_lifecycle;"
                "from memory_store import get_chat_context_with_summary;"
                "print(json.dumps([inspect_lifecycle('karan','Arthur',sys.argv[1]),"
                "get_chat_context_with_summary('karan','Arthur','tea',sys.argv[1])]))")
        result = json.loads(subprocess.check_output([sys.executable, "-B", "-c", code, str(self.db)], text=True))
        self.assertEqual(result[0]["entries"][0]["state"], "suppressed")
        self.assertEqual(result[1], [[], [], None])

    def test_cli_inspect_and_mutation_use_real_disposable_database(self):
        self.save("I prefer tea.")
        base = [sys.executable, "-B", "memory_lifecycle.py", "--db", str(self.db), "--player-id", "karan", "--npc-id", "Arthur"]
        subprocess.check_output([*base, "init"], text=True)
        result = json.loads(subprocess.check_output([*base, "suppress", "--source-id", "1"], text=True))
        self.assertEqual(result["state"], "suppressed")
        before = self.db.read_bytes()
        inspected = json.loads(subprocess.check_output([*base, "inspect"], text=True))
        self.assertEqual(inspected["entries"][0]["state"], "suppressed")
        self.assertEqual(before, self.db.read_bytes())

    def test_suppressed_sources_are_not_sent_to_explicit_summarizer(self):
        self.save("My favorite weapon is a silver spear.")
        self.save("My sister's name is Mira.")
        self.age()
        self.init()
        self.change(1, "suppress")
        client = SimpleNamespace(chat=AsyncMock(return_value=SimpleNamespace(message=SimpleNamespace(content=json.dumps({
            "decisions": [{"message_id": 3, "category": "relationship"}, {"message_id": 5, "category": "ignore"}]})))))
        result = asyncio.run(summarize_pair("karan", "Arthur", self.db, client=client))
        request = client.chat.await_args.kwargs
        self.assertNotIn("silver spear", json.dumps(request))
        self.assertEqual([e["source_message_id"] for e in result["summary"]["entries"]], [3])
        self.assertEqual(result["processed_source_ids"], [1, 3, 5])

    def test_suppression_during_summary_generation_is_rechecked_at_publication(self):
        self.save("My favorite weapon is a silver spear.")
        self.age()
        self.init()

        async def generate(**kwargs):
            self.change(1, "suppress")
            return SimpleNamespace(message=SimpleNamespace(content=json.dumps({"decisions": [
                {"message_id": 1, "category": "preference"}, {"message_id": 3, "category": "ignore"}]})))

        result = asyncio.run(summarize_pair("karan", "Arthur", self.db, client=SimpleNamespace(chat=generate)))
        self.assertEqual(result["summary"]["entries"], [])
        self.assertFalse(result["selection_review"][0]["retained"])

    def test_all_inactive_summary_batch_advances_without_model_call(self):
        self.save("My favorite weapon is a spear.")
        self.save("My sister's name is Mira.")
        self.age()
        self.init()
        for source in [1, 3, 5]:
            self.change(source, "suppress")
        client = SimpleNamespace(chat=AsyncMock())
        result = asyncio.run(summarize_pair("karan", "Arthur", self.db, client=client))
        client.chat.assert_not_awaited()
        self.assertEqual(result["summary"]["covered_through_id"], 5)
        self.assertEqual(result["summary"]["entries"], [])

    def test_restoration_during_selection_reports_actual_publication_result(self):
        self.save("I prefer tea.")
        self.age()
        self.init()
        self.change(1, "suppress")

        async def generate(**kwargs):
            self.assertNotIn("I prefer tea.", json.dumps(kwargs))
            self.change(1, "restore")
            return SimpleNamespace(message=SimpleNamespace(content=json.dumps({
                "decisions": [{"message_id": 3, "category": "ignore"}]})))

        result = asyncio.run(summarize_pair("karan", "Arthur", self.db, client=SimpleNamespace(chat=generate)))
        self.assertEqual(result["summary"]["entries"][0]["statement"], "I prefer tea.")
        self.assertTrue(result["selection_review"][0]["retained"])

    def test_reversion_to_previous_preference_is_an_explicit_current_claim(self):
        self.init()
        for text in ["My favorite weapon is a silver spear.", "My favorite weapon is now an axe.",
                     "I changed my mind. My favorite weapon is a silver spear again."]:
            self.save(text)
        rows = self.inspect()["entries"]
        self.assertEqual([r["state"] for r in rows], ["superseded", "superseded", "active"])
        self.assertEqual([r["superseded_by_id"] for r in rows], [3, 5, None])
        self.assertEqual(personal_claim(rows[2]["statement"]), ("my favorite weapon", "a silver spear", True))
        self.assertNotIn("now an axe", json.dumps(self.context()))
        reply = safe_memory_reply("A guess.", "What is my favorite weapon?", evidence_statements(*self.context()))
        self.assertIn("silver spear again", reply)

    def test_superseded_duplicate_does_not_hide_later_return_to_exact_statement(self):
        self.init()
        for text in ["My favorite color is now amber.", "My favorite color is now violet.",
                     "My favorite color is now amber."]:
            self.save(text)
        self.assertTrue(self.inspect()["entries"][2]["available_for_context"])
        self.assertIn("now amber", json.dumps(self.context("favorite color")))
        self.assertNotIn("violet", json.dumps(self.context("favorite color")))

    def test_assistant_turns_before_hidden_fact_remain_available(self):
        self.init()
        self.save("Hello", "I patrol the north gate.")
        source = self.save("I prefer tea.", "You prefer tea.")
        self.save("Goodbye", "You prefer tea, traveler.")
        self.change(source, "suppress")
        recent = get_recent_messages("karan", "Arthur", db_path=self.db)
        self.assertIn({"role": "assistant", "content": "I patrol the north gate."}, recent)
        self.assertNotIn("You prefer tea", json.dumps(recent))

    def test_assistant_cutoff_accounts_for_an_earlier_duplicate_source(self):
        self.init()
        self.save("Hello", "I patrol the north gate.")
        self.save("I prefer tea.", "You prefer tea.")
        self.save("Goodbye", "Farewell.")
        later = self.save("I PREFER  tea.", "You prefer tea.")
        self.change(later, "suppress")
        recent = get_recent_messages("karan", "Arthur", db_path=self.db)
        self.assertIn({"role": "assistant", "content": "I patrol the north gate."}, recent)
        self.assertNotIn("prefer tea", json.dumps(recent).lower())
        self.assertEqual(self.inspect()["assistant_history_cutoff_id"], 3)

    def test_forged_cross_topic_correction_link_fails_closed(self):
        self.init()
        self.save("My favorite weapon is a spear.")
        self.save("My home is near the river.")
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute("UPDATE memory_lifecycle SET state='superseded',superseded_by_id=3 WHERE source_message_id=1")
        with self.assertRaises(LifecycleError):
            self.context()

    def test_changed_correction_target_rejects_mutation_and_rolls_back(self):
        self.init()
        self.save("My favorite weapon is a spear.")
        self.save("My favorite weapon is now an axe.")
        with closing(sqlite3.connect(self.db)) as connection, connection:
            connection.execute("UPDATE messages SET content='My favorite weapon is now a bow.' WHERE id=3")
        before = self.data()
        with self.assertRaises(LifecycleError):
            self.change(1, "protect")
        self.assertEqual(before, self.data())

    def test_manual_supersession_preserves_deliberate_suppression(self):
        self.init()
        self.save("My favorite weapon is a spear.")
        self.change(1, "suppress")
        self.save("My favorite weapon is now an axe.")
        result = self.change(1, "supersede", replacement_id=3)
        self.assertEqual(result["state"], "suppressed")
        self.assertEqual(result["superseded_by_id"], 3)

    def test_negative_correction_does_not_invent_an_alternative_preference(self):
        self.init()
        self.save("My favorite weapon is a silver spear.")
        self.save("Correction: my favorite weapon is not an axe.")
        self.assertEqual(self.inspect()["entries"][0]["state"], "active")
        self.assertIsNone(personal_claim("Correction: my favorite weapon is not an axe."))

    def test_equivalent_corrected_value_is_not_a_new_conflict(self):
        statements = ["My favorite weapon is now an axe.", "My favorite weapon is an axe."]
        answer = safe_memory_reply("You prefer an axe.", "What is my favorite weapon?", statements)
        self.assertEqual(answer, "You prefer an axe.")

    def test_archived_summaries_do_not_consume_active_capacity_and_restore_is_atomic(self):
        self.init()
        for index in range(16):
            self.save(f"My personal token is token{index}.")
        self.age()
        self.summary()
        self.change(1, "suppress")
        self.save("My personal token is extra.")
        self.age()
        self.summary()
        saved = get_summary("karan", "Arthur", self.db)
        self.assertEqual(len(saved["entries"]), 17)
        self.assertEqual(len(self.context("personal token")[2]["entries"]), 16)
        before = self.data()
        with self.assertRaisesRegex(LifecycleError, "capacity"):
            self.change(1, "restore")
        self.assertEqual(before, self.data())

    def test_chat_and_browser_contracts_use_filtered_data_and_preserve_raw_archive(self):
        self.save("I prefer tea.", "You prefer tea.")
        self.init()
        self.change(1, "suppress")
        model = AsyncMock(return_value=SimpleNamespace(message=SimpleNamespace(content="I don't have that information in the available context.")))
        with patch.object(main, "DATABASE_PATH", self.db), patch.object(main, "DEMO_ENABLED", True), \
             patch.object(main, "SUMMARY_CONTEXT_ENABLED", True), patch.object(main.llm, "chat", model):
            with TestClient(main.app, base_url="http://127.0.0.1:8001", client=("127.0.0.1", 45000)) as client:
                preview = client.post("/demo/api/context", json={"player_id": "karan", "npc_id": "Arthur", "message": "tea"}).json()
                self.assertEqual(preview["active_recent_messages"], [])
                self.assertEqual(preview["recent_messages"][0]["content"], "I prefer tea.")
                self.assertEqual(preview["memory_lifecycle"]["entries"][0]["state"], "suppressed")
                self.assertIn("Memory lifecycle", client.get("/demo").text)
                response = client.post("/chat", json={"player_id": "karan", "npc_id": "Arthur", "message": "What do you remember about me?"})
                self.assertEqual(set(response.json()), {"npc_id", "reply"})
                self.assertEqual(response.status_code, 200)
                self.assertNotIn("I prefer tea.", json.dumps(model.await_args.kwargs))


if __name__ == "__main__":
    unittest.main()
