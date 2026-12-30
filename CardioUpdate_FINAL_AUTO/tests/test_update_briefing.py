import sys
import unittest
import json
import tempfile
import types
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import update_briefing as briefing


class BriefingReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.pool = [{
            "pmid": "123",
            "title": "Recent preventive cardiology study",
            "journalTitle": "Journal",
            "source_database": "PubMed",
            "abstractText": "METHODS: We enrolled 100 adults. RESULTS: Hospitalizations decreased from 20% to 10%. CONCLUSIONS: Larger trials are required.",
        }]

    def test_invalid_ai_items_are_rejected(self):
        data = {"items": [{"source_n": 99, "title": "Invented"}]}
        self.assertEqual(briefing.parsed_ai_items(data, self.pool), [])
        self.assertEqual(briefing.parsed_ai_items({"items": [{"source_n": -1}]}, self.pool), [])
        self.assertEqual(briefing.parsed_ai_items([], self.pool), [])

    def test_fallback_keeps_verified_source_link(self):
        with patch.object(briefing, "translate_extract", return_value="Se incluyeron 100 adultos. Las hospitalizaciones disminuyeron del 20% al 10%. Se requieren estudios mayores."):
            items = briefing.fallback_items(self.pool)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["url"], "https://pubmed.ncbi.nlm.nih.gov/123/")
        self.assertIn("del 20% al 10%", items[0]["summary"])
        self.assertEqual(items[0]["summary_source"], "abstract_es")
        self.assertNotIn("what_happened", items[0])


class ClinicalCardiologyBriefingTests(unittest.TestCase):
    def source(self, number, specialty=None, title="Heart failure cohort study", pubtypes=None):
        return {
            "pmid": str(number), "title": title,
            "abstractText": "Adults with cardiovascular disease were followed for clinical outcomes.",
            "journalTitle": "Clinical journal", "source_database": "PubMed",
            "firstPublicationDate": date.today().isoformat(),
            "pubTypeList": {"pubType": pubtypes or ["Journal Article"]},
            "search_domains": [specialty or briefing.SEARCH_DOMAINS[3][0]],
        }

    def item(self, index):
        return {"source_n": index, "summary": "Hallazgo documentado. Relevancia y limitaciones. Interpretación clínica prudente."}

    def test_ten_articles_keep_editorial_order_and_verified_metadata(self):
        pool = [self.source(n) for n in range(12)]
        order = list(reversed(range(12)))
        items = briefing.parsed_ai_items({"items": [self.item(i) for i in order]}, pool)
        self.assertEqual(len(items), 10)
        self.assertEqual([x["source_title"] for x in items], [pool[i]["title"] for i in order[:10]])
        self.assertEqual([x["url"] for x in items], [briefing.url(pool[i]) for i in order[:10]])
        self.assertEqual(items[0]["specialty"], briefing.SEARCH_DOMAINS[3][0])
        self.assertEqual(items[0]["publication_date"], date.today().isoformat())

    def test_europe_pmc_nested_journal_reaches_both_editorial_modes(self):
        source = self.source(1)
        del source["journalTitle"]
        source["journalInfo"] = {"journal": {"title": "European Heart Journal"}}
        items = briefing.parsed_ai_items({"items": [self.item(0)]}, [source])
        self.assertEqual(items[0]["journal"], "European Heart Journal")
        with patch.object(briefing, "translate_extract", return_value="Se estudió la población."):
            self.assertEqual(briefing.fallback_items([source])[0]["journal"], "European Heart Journal")

    def test_prevention_terms_and_database_do_not_override_clinical_design(self):
        prevention = self.source(1, title="LDL cholesterol apoB lipoprotein(a) carotid plaque CAC score review", pubtypes=["Review"])
        hf = self.source(2, title="Heart failure treatment: a randomized trial", pubtypes=["Randomized Controlled Trial"])
        self.assertGreater(briefing.score(hf), briefing.score(prevention))
        prevention["title"] = hf["title"]
        prevention["pubTypeList"] = hf["pubTypeList"]
        prevention["source_database"] = "Europe PMC"
        self.assertEqual(briefing.score(prevention), briefing.score(hf))

    def test_systematic_review_is_not_misclassified_as_randomized_trial(self):
        review = self.source(1, title="Heart failure: systematic review of randomized trials", pubtypes=["Meta-Analysis"])
        trial = self.source(2, title="Heart failure randomized trial", pubtypes=["Randomized Controlled Trial"])
        self.assertGreater(briefing.score(trial), briefing.score(review))

    def test_all_areas_can_reach_shortlist_despite_large_prevention_pool(self):
        prevention = briefing.SEARCH_DOMAINS[0][0]
        pool = [self.source(n, prevention, "Coronary prevention randomized trial", ["Randomized Controlled Trial"]) for n in range(100)]
        for n, (specialty, _) in enumerate(briefing.SEARCH_DOMAINS[1:], 100):
            pool.append(self.source(n, specialty))
        candidates = briefing.shortlist(pool)
        self.assertEqual(len(candidates), 60)
        represented = {s for x in candidates for s in x["search_domains"]}
        self.assertEqual(represented, briefing.SPECIALTIES)

    def test_final_edition_has_no_specialty_quota(self):
        pool = [self.source(n) for n in range(10)]
        items = briefing.parsed_ai_items({"items": [self.item(n) for n in range(10)]}, pool)
        self.assertEqual(len(items), 10)
        self.assertEqual(len({x["specialty"] for x in items}), 1)

    def test_duplicate_incomplete_and_out_of_range_references_are_rejected(self):
        pool = [self.source(n) for n in range(3)]
        invalid = [self.item(0), self.item(0), self.item(99), self.item(-1), self.item(True), self.item(1.5), {"source_n": 1}]
        self.assertEqual(len(briefing.parsed_ai_items({"items": invalid}, pool)), 1)

    def test_fallback_has_ten_unique_sources_and_no_invented_findings(self):
        pool = [self.source(n) for n in range(12)]
        with patch.object(briefing, "translate_extract", return_value="Se siguió a adultos con enfermedad cardiovascular."):
            items = briefing.fallback_items([pool[0]] + pool)
        self.assertEqual(len(items), 10)
        self.assertEqual(len({x["url"] for x in items}), 10)
        self.assertTrue(all(x["summary"] == "Se siguió a adultos con enfermedad cardiovascular." for x in items))
        self.assertTrue(all(x["summary_source"] == "abstract_es" for x in items))

    def test_structured_abstract_prioritizes_findings_and_keeps_complete_sentences(self):
        source = self.source(1)
        source["abstractText"] = (
            "BACKGROUND: We tested a treatment in heart failure. "
            "METHODS: A total of 240 adults were randomized. "
            "RESULTS: Hospitalization occurred in 15% versus 25% (HR 0.60, 95% CI 0.42–0.85). "
            "CONCLUSIONS: The findings require independent confirmation."
        )
        excerpt = briefing.abstract_extract(source["abstractText"])
        for phrase in ("240 adults", "15% versus 25%", "HR 0.60", "independent confirmation"):
            self.assertIn(phrase, excerpt)
        self.assertNotIn("vigilancia bibliográfica", excerpt)
        self.assertNotIn("RESULTS:", excerpt)
        

    def test_metadata_only_is_not_published_as_a_clinical_summary(self):
        source = self.source(1)
        source.pop("abstractText")
        self.assertEqual(briefing.fallback_items([source]), [])
        self.assertEqual(briefing.parsed_ai_items({"items": [self.item(0)]}, [source]), [])

    def test_local_translation_is_used_and_labelled(self):
        source = self.source(1)
        with patch.object(briefing, "translate_extract", return_value="Resumen traducido."):
            item = briefing.fallback_items([source])[0]
        self.assertEqual(item["summary"], "Resumen traducido.")
        self.assertEqual(item["summary_source"], "abstract_es")

    def test_failed_or_english_translation_is_not_published(self):
        source = self.source(1)
        for translation in ("", "The patients were followed for clinical outcomes."):
            with self.subTest(translation=translation), patch.object(briefing, "translate_extract", return_value=translation):
                item = briefing.fallback_items([source])[0]
                self.assertEqual(item["summary"], "")
                self.assertEqual(item["summary_source"], "translation_pending")
                self.assertEqual(item["url"], briefing.url(source))

    def test_ai_english_summary_is_rejected(self):
        self.assertEqual(briefing.parsed_ai_items({"items":[{"source_n":0,"summary":"The study assessed patients with heart failure."}]}, [self.source(0)]), [])

    def test_translation_retries_complete_sentences_preserving_numbers(self):
        original = "We enrolled 120 patients. Mortality was 15% versus 25%."
        with patch.object(briefing, "local_translate", side_effect=[
            "Se incluyeron 120 pacientes. La mortalidad fue del 51% frente al 25%.",
            "Se incluyeron 120 pacientes.",
            "La mortalidad fue del 15% frente al 25%.",
        ]), patch.object(briefing, "_TRANSLATION_UNAVAILABLE", False):
            result = briefing.translate_extract(original)
        self.assertIn("15% frente al 25%", result)
        self.assertNotIn("51%", result)

    def test_translation_fails_closed_if_numbers_cannot_be_verified(self):
        with patch.object(briefing, "local_translate", return_value="La mortalidad fue del 50%."), patch.object(briefing, "_TRANSLATION_UNAVAILABLE", False):
            self.assertEqual(briefing.translate_extract("Mortality was 15%."), "")

    def test_numeric_signature_preserves_precision(self):
        self.assertEqual(briefing.number_signature("HR 0.60; 15%"), briefing.number_signature("HR 0,60; 15%"))
        self.assertNotEqual(briefing.number_signature("HR 0.60; 15%"), briefing.number_signature("HR 0.60; 51%"))

    def test_protocol_without_results_is_not_ranked_as_trial(self):
        self.assertFalse(briefing.eligible_source(self.source(1, title="Heart failure: protocol for a randomized controlled trial")))

    def test_filter_rejects_old_noncardiac_preclinical_and_isolated_cases(self):
        self.assertTrue(briefing.eligible_source(self.source(0)))
        old = self.source(1)
        old["firstPublicationDate"] = (date.today() - timedelta(days=30)).isoformat()
        noncardiac = self.source(2, title="Dental restoration study")
        noncardiac["abstractText"] = "A comparison of dental materials."
        animal = self.source(3, title="Heart failure treatment in mice")
        case = self.source(4, pubtypes=["Case Reports"])
        for source in [old, noncardiac, animal, case]:
            with self.subTest(source=source["pmid"]):
                self.assertFalse(briefing.eligible_source(source))

    def test_ai_receives_only_bounded_multispecialty_evidence(self):
        pool = [self.source(n) for n in range(70)]
        response = types.SimpleNamespace(output_text=json.dumps({"items": [self.item(59), self.item(60)]}))
        create = unittest.mock.Mock(return_value=response)
        client = types.SimpleNamespace(responses=types.SimpleNamespace(create=create))
        module = types.SimpleNamespace(OpenAI=lambda: client)
        with patch.dict(sys.modules, {"openai": module}):
            items = briefing.ai_items(pool)
        self.assertEqual(len(items), 1)
        sent = create.call_args.kwargs["input"]
        evidence = json.loads(sent.split("\nEVIDENCIA:\n", 1)[1])
        self.assertEqual(len(evidence), 60)
        self.assertIn("Selecciona 10", sent)
        self.assertIn("mayor a menor", sent)
        self.assertIn("prevención NO debe desplazar", sent)
        self.assertIn("publication_types", evidence[0])

    def test_main_keeps_cycle_history_deduplicates_and_publishes_ten(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "briefings.json"
            today = date.today()
            saturday = today - timedelta(days=(today.weekday() - 5) % 7)
            history = []
            if today > saturday:
                history = [{"date": saturday.isoformat(), "items": [{"url": briefing.url(self.source(0))}]}]
            output.write_text(json.dumps(history), encoding="utf-8")
            sources = [self.source(n) for n in range(15)]
            def select(pool):
                self.assertEqual({s for x in pool for s in x["search_domains"]}, briefing.SPECIALTIES)
                if history:self.assertNotIn(briefing.url(sources[0]), [briefing.url(x) for x in pool])
                return briefing.parsed_ai_items({"items": [self.item(n) for n in range(10)]}, pool)
            with patch.object(briefing, "OUT", output), patch.object(briefing, "pubmed_search", return_value=sources), patch.object(briefing, "epmc_search", return_value=[]), patch.object(briefing, "ai_items", side_effect=select), patch.dict("os.environ", {"OPENAI_API_KEY": "unit-test-placeholder"}):
                briefing.main()
            editions = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(editions[0]["date"], today.isoformat())
            self.assertEqual(len(editions[0]["items"]), 10)
            self.assertEqual(editions[0]["selection_policy"], briefing.SELECTION_POLICY)
            self.assertEqual(editions[0]["selection_mode"], "ai")
            self.assertEqual(editions[0]["summary_format"], briefing.SUMMARY_FORMAT)
            self.assertEqual(editions[1:], history)


if __name__ == "__main__":
    unittest.main()

