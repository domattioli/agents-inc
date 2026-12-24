import unittest
from agents_inc.verifier import verify, passed

SRC = "Clause 3. Tenant pays rent monthly.\n\nClause 8. Tenant pays rent quarterly."

class VerifierTest(unittest.TestCase):
    def test_exact_quote_in_right_paragraph_matches(self):
        r = verify(SRC, "lease", [{"text": "rent is monthly", "quote": "pays rent monthly", "anchor": "lease#p1"}])
        self.assertEqual((r.checked, r.matched), (1, 1))
        self.assertTrue(passed(r))

    def test_forged_quote_fails(self):
        r = verify(SRC, "lease", [{"text": "x", "quote": "pays rent weekly", "anchor": "lease#p1"}])
        self.assertFalse(passed(r))
        self.assertEqual(r.failures[0]["reason"], "quote_not_in_anchor")

    def test_wrong_anchor_fails(self):
        r = verify(SRC, "lease", [{"text": "x", "quote": "pays rent monthly", "anchor": "lease#p2"}])
        self.assertEqual(r.failures[0]["reason"], "quote_not_in_anchor")

    def test_bad_anchor_format_fails(self):
        r = verify(SRC, "lease", [{"text": "x", "quote": "Clause", "anchor": "lease#zz"}])
        self.assertEqual(r.failures[0]["reason"], "bad_anchor")

    def test_hash_is_sha256(self):
        self.assertEqual(len(verify(SRC, "lease", []).source_hash), 64)

    def test_zero_claims_not_passed(self):
        r = verify(SRC, "lease", [])
        self.assertEqual(r.checked, 0)
        self.assertEqual(r.matched, 0)
        self.assertFalse(passed(r))

    def test_negation_prefix_forgery_fails(self):
        # "unsigned 16-bit" should not match quote "signed 16-bit"
        SRC2 = "This is an unsigned 16-bit value."
        r = verify(SRC2, "spec", [{"text": "x", "quote": "signed 16-bit", "anchor": "spec#p1"}])
        self.assertFalse(passed(r))
        self.assertEqual(r.failures[0]["reason"], "quote_not_in_anchor")

    def test_quote_cut_out_of_a_number_or_compound_word_fails(self):
        # Each quote is a substring of the source but says something else.
        cases = [
            ("The fee is $1,500 dollars.", "500 dollars"),
            ("The dose is 1.3 mg daily.", "3 mg daily"),
            ("Use 1/2 cup of salt.", "2 cup of salt"),
            ("Give 10–20 days of notice.", "20 days of notice"),
            ("Revenue changed by -5% in May.", "5% in May"),
            ("The project costs 1.5 million.", "The project costs 1"),
            ("This is a non-binding agreement.", "binding agreement"),
            ("The loan is risk-free.", "The loan is risk"),
            ("You can't sublet the unit.", "You can"),
            ("You can’t sublet the unit.", "You can"),
        ]
        for source, quote in cases:
            with self.subTest(source=source, quote=quote):
                r = verify(source, "s", [{"text": "x", "quote": quote, "anchor": "s#p1"}])
                self.assertFalse(passed(r))
                self.assertEqual(r.failures[0]["reason"], "quote_not_in_anchor")

    def test_quote_without_a_word_or_number_is_no_evidence(self):
        for quote in ("-", "...", "( )"):
            with self.subTest(quote=quote):
                r = verify("Rent - paid monthly ... ( ) by the tenant.", "s",
                           [{"text": "Pets are allowed", "quote": quote, "anchor": "s#p1"}])
                self.assertFalse(passed(r))

    def test_whole_words_and_numbers_still_match(self):
        cases = [
            ("The fee is $1,500 dollars.", "1,500 dollars"),
            ("The fee is $1,500 dollars.", "$1,500"),
            ("The dose is 1.3 mg daily.", "1.3 mg"),
            ("Revenue changed by -5% in May.", "-5% in May"),
            ("Pay in 2026.", "in 2026"),
            ("Options: 1, 2, 3.", "2, 3"),
            ("This is a non-binding agreement.", "non-binding agreement"),
            ("The rent - paid monthly - is due.", "paid monthly"),
            ("The tenant's deposit is held.", "the tenant"),
            ("See (p3) for the rule.", "(p3)"),
        ]
        for source, quote in cases:
            with self.subTest(source=source, quote=quote):
                self.assertTrue(passed(verify(source, "s", [{"text": "x", "quote": quote, "anchor": "s#p1"}])))

class CheckDraftTest(unittest.TestCase):
    def test_check_draft_counts_cited(self):
        from agents_inc.verifier import check_draft
        draft = "Paragraph one (p2). Paragraph two (p3). Paragraph three (p4)."
        result = check_draft(draft, {"2", "3", "4"})
        self.assertEqual(result["sentences"], 3)
        self.assertEqual(result["cited"], 3)
        self.assertEqual(result["uncited_sentences"], [])
        self.assertEqual(result["bad_citations"], [])

    def test_check_draft_flags_uncited_sentence(self):
        from agents_inc.verifier import check_draft
        draft = "Paragraph one (p2). Paragraph two. Paragraph three (p4)."
        result = check_draft(draft, {"2", "3", "4"})
        self.assertEqual(result["sentences"], 3)
        self.assertEqual(result["cited"], 2)
        self.assertIn("Paragraph two.", result["uncited_sentences"])
        self.assertEqual(result["bad_citations"], [])

    def test_check_draft_flags_an_uncited_list_item(self):
        from agents_inc.verifier import check_draft
        draft = "Key points:\n- Pets are allowed\n- Rent is due monthly (p2)\n* The deposit is held"
        result = check_draft(draft, {"2"})
        self.assertEqual(result["sentences"], 3)
        self.assertEqual(result["uncited_sentences"],
                         ["Key points:\n- Pets are allowed", "* The deposit is held"])

    def test_check_draft_flags_an_uncited_item_that_ends_in_a_colon(self):
        from agents_inc.verifier import check_draft
        result = check_draft("- Cost is high:\n- Speed is low (p2)", {"2"})
        self.assertEqual(result["uncited_sentences"], ["- Cost is high:"])
        result = check_draft("Done (p2).\n  - Cost is high:\n  - Speed is low (p2)", {"2"})
        self.assertEqual(result["uncited_sentences"], ["- Cost is high:"])
        for draft in ("Key points:\n- Pets are allowed:\n- Rent is due (p2)", "- Cost\n  is high:\n- Rent is due (p2)"):
            with self.subTest(draft=draft):
                self.assertEqual(len(check_draft(draft, {"2"})["uncited_sentences"]), 1)
        for lead_in in ("Key points:\n\n- Speed is low (p2)", "- Speed:\n  - It is low (p2)"):
            with self.subTest(lead_in=lead_in):
                self.assertEqual(check_draft(lead_in, {"2"})["uncited_sentences"], [])

    def test_a_quote_that_is_the_end_of_a_contraction_is_no_evidence(self):
        for source, quote in (("You can't sublet.", "t"), ("They're late.", "re late"), ("It\u2019s due.", "s due")):
            with self.subTest(quote=quote):
                self.assertFalse(passed(verify(source, "s", [{"text": "x", "quote": quote, "anchor": "s#p1"}])))
        self.assertTrue(passed(verify("L'homme est ici.", "s", [{"text": "x", "quote": "homme est", "anchor": "s#p1"}])))

    def test_check_draft_accepts_a_fully_cited_list(self):
        from agents_inc.verifier import check_draft
        draft = "Key points:\n- Rent is due monthly (p2)\n- The deposit is held (p3)"
        self.assertEqual(check_draft(draft, {"2", "3"})["uncited_sentences"], [])

    def test_check_draft_bad_citation(self):
        from agents_inc.verifier import check_draft
        draft = "Paragraph one (p2). Paragraph two (p9)."
        result = check_draft(draft, {"2", "3"})
        self.assertEqual(result["sentences"], 2)
        self.assertEqual(result["cited"], 2)
        self.assertIn("9", result["bad_citations"])

if __name__ == "__main__":
    unittest.main()
