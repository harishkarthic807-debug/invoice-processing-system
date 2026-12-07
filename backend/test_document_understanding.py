import unittest

from document_understanding import add_extraction_field_evidence, analyze_document_pages, select_extraction_lines


VENDOR_GSTIN = "33ABCDE1234F1Z5"
BUYER_GSTIN = "27PQRSX1234A1Z9"


def page_lines(page_number, lines, confidence=0.95):
    return [
        {
            "text": line,
            "confidence": confidence,
            "page_number": page_number,
        }
        for line in lines
    ]


def invoice_page(number="INV-1001", total="1,180.00", copy="", confidence=0.95, extra=()):
    return page_lines(1, [
        "TAX INVOICE",
        copy,
        f"Invoice Number: {number}" if number else "Invoice Number unreadable",
        "Invoice Date: 26-11-2026",
        f"Vendor GSTIN: {VENDOR_GSTIN}",
        f"Buyer GSTIN: {BUYER_GSTIN}",
        "Vendor: Northwind Supplies",
        f"Grand Total: INR {total}",
        *extra,
    ], confidence)


class DocumentUnderstandingTests(unittest.TestCase):
    def test_single_page_invoice_is_classified_and_selected(self):
        lines = invoice_page()
        analysis = analyze_document_pages(lines)

        self.assertEqual(analysis["page_count"], 1)
        self.assertEqual(analysis["pages"][0]["document_type"], "tax_invoice")
        self.assertEqual(analysis["invoice_groups"][0]["invoice_number"], "INV-1001")
        self.assertFalse(analysis["multiple_invoices_detected"])
        self.assertEqual(len(select_extraction_lines(lines, analysis)), len(lines))

    def test_multi_page_invoice_continuations_stay_in_one_copy_group(self):
        first_page = invoice_page()
        second_page = page_lines(2, [
            "TAX INVOICE - CONTINUED",
            "Invoice Number: INV-1001",
            "Item description: Replacement filters",
            "Quantity 2",
            "Grand Total: INR 1,180.00",
        ])
        analysis = analyze_document_pages(first_page + second_page)

        self.assertEqual(analysis["page_count"], 2)
        self.assertEqual(analysis["invoice_groups"][0]["page_numbers"], [1, 2])
        self.assertEqual(len(analysis["copy_groups"]), 1)
        self.assertEqual(analysis["extraction_page_numbers"], [1, 2])

    def test_original_duplicate_and_triplicate_are_grouped_and_best_quality_selected(self):
        original = invoice_page(copy="Original for Recipient", confidence=0.61)
        duplicate = page_lines(2, [
            "TAX INVOICE", "Duplicate for Transporter", "Invoice Number: INV-1001",
            "Invoice Date: 26-11-2026", f"Vendor GSTIN: {VENDOR_GSTIN}",
            f"Buyer GSTIN: {BUYER_GSTIN}", "Vendor: Northwind Supplies", "Grand Total: INR 1,180.00",
        ], confidence=0.98)
        triplicate = page_lines(3, [
            "TAX INVOICE", "Triplicate for Supplier", "Invoice Number: INV-1001",
            "Invoice Date: 26-11-2026", f"Vendor GSTIN: {VENDOR_GSTIN}",
            f"Buyer GSTIN: {BUYER_GSTIN}", "Vendor: Northwind Supplies", "Grand Total: INR 1,180.00",
        ], confidence=0.83)
        analysis = analyze_document_pages(original + duplicate + triplicate)

        self.assertEqual(len(analysis["invoice_groups"]), 1)
        self.assertEqual(len(analysis["copy_groups"]), 3)
        self.assertEqual(analysis["primary_copy_group_id"], "invoice-1-duplicate")
        self.assertEqual(analysis["extraction_page_numbers"], [2])
        self.assertEqual([page["copy_type"] for page in analysis["pages"]], ["original", "duplicate", "triplicate"])

    def test_slight_ocr_differences_do_not_hide_unlabelled_repeated_copies(self):
        original = invoice_page(extra=("Subtotal: 1,000.00", "CGST 90.00", "SGST 90.00"))
        duplicate = page_lines(2, [
            "TAX INVOICE", "Inv0ice Number: INV-1001", "Invoice Date: 26-11-2026",
            f"Vendor GSTIN: {VENDOR_GSTIN}", f"Buyer GSTIN: {BUYER_GSTIN}",
            "Vendor: Northwind Supplies", "Grand Total: INR 1,180.00",
            "Subtotal: 1,000.00", "CGST 90.00", "SGST 90.00",
        ], confidence=0.89)
        analysis = analyze_document_pages(original + duplicate)

        self.assertEqual(len(analysis["invoice_groups"]), 1)
        self.assertEqual(len(analysis["copy_groups"]), 2)
        self.assertEqual(len(analysis["extraction_page_numbers"]), 1)

    def test_same_invoice_number_with_different_vendor_is_not_grouped(self):
        first = invoice_page()
        second = page_lines(2, [
            "TAX INVOICE", "Invoice Number: INV-1001", "Invoice Date: 26-11-2026",
            "Vendor GSTIN: 29LMNOP1234C1Z7", "Buyer GSTIN: 27PQRSX1234A1Z9",
            "Vendor: Fabrikam Parts", "Grand Total: INR 1,180.00",
        ])
        analysis = analyze_document_pages(first + second)

        self.assertTrue(analysis["multiple_invoices_detected"])
        self.assertEqual(len(analysis["invoice_groups"]), 2)
        self.assertIn("page(s) 1", analysis["multiple_invoice_message"])
        self.assertIn("page(s) 2", analysis["multiple_invoice_message"])

    def test_different_invoice_numbers_from_same_vendor_are_not_merged(self):
        first = invoice_page()
        second = page_lines(2, [
            "TAX INVOICE", "Invoice Number: INV-1002", "Invoice Date: 26-11-2026",
            f"Vendor GSTIN: {VENDOR_GSTIN}", f"Buyer GSTIN: {BUYER_GSTIN}",
            "Vendor: Northwind Supplies", "Grand Total: INR 1,180.00",
        ])
        analysis = analyze_document_pages(first + second)

        self.assertEqual(len(analysis["invoice_groups"]), 2)
        self.assertTrue(analysis["multiple_invoices_detected"])

    def test_missing_invoice_number_uses_multiple_signals_and_requires_review(self):
        lines = invoice_page(number=None)
        analysis = analyze_document_pages(lines)

        self.assertEqual(len(analysis["invoice_groups"]), 1)
        self.assertFalse(analysis["invoice_groups"][0]["identity_confident"])
        self.assertTrue(analysis["review_required"])
        self.assertTrue(any("no confidently read invoice number" in warning for warning in analysis["warnings"]))

    def test_missing_invoice_numbers_group_similar_copies_only_with_supporting_identity_signals(self):
        first = invoice_page(number=None)
        second = page_lines(2, [
            "TAX INVOICE", "Invoice Number unreadable", "Invoice Date: 26-11-2026",
            f"Vendor GSTIN: {VENDOR_GSTIN}", f"Buyer GSTIN: {BUYER_GSTIN}",
            "Vendor: Northwind Supplies", "Grand Total: INR 1,180.00",
        ], confidence=0.82)
        analysis = analyze_document_pages(first + second)

        self.assertEqual(len(analysis["invoice_groups"]), 1)
        self.assertEqual(len(analysis["copy_groups"]), 2)
        self.assertEqual(len(analysis["extraction_page_numbers"]), 1)

    def test_conflicting_totals_are_reported_across_copies(self):
        first = invoice_page(copy="Original for Recipient", total="1,180.00")
        second = page_lines(2, [
            "TAX INVOICE", "Duplicate for Transporter", "Invoice Number: INV-1001",
            "Invoice Date: 26-11-2026", f"Vendor GSTIN: {VENDOR_GSTIN}",
            f"Buyer GSTIN: {BUYER_GSTIN}", "Vendor: Northwind Supplies", "Grand Total: INR 1,280.00",
        ])
        analysis = analyze_document_pages(first + second)

        self.assertEqual(analysis["conflicts"][0]["field"], "total_amount")
        self.assertTrue(analysis["review_required"])
        self.assertTrue(any("Conflicting total amount" in warning for warning in analysis["warnings"]))

    def test_unambiguous_page_evidence_supplements_missing_tax_fields(self):
        lines = invoice_page(extra=("Subtotal: 1,000.00", "CGST 9%: 90.00", "SGST 9%: 90.00"))
        analysis = analyze_document_pages(lines)
        invoice = {
            "invoice_number": None,
            "invoice_date": None,
            "vendor_gstin": None,
            "subtotal": None,
            "cgst": None,
            "sgst": None,
            "igst": None,
            "total_amount": None,
            "vendor_name": None,
            "customer_name": None,
        }
        add_extraction_field_evidence(analysis, invoice, lines)

        self.assertEqual(invoice["invoice_date"], "2026-11-26")
        self.assertEqual(invoice["vendor_gstin"], VENDOR_GSTIN)
        self.assertEqual(invoice["subtotal"], 1000.0)
        self.assertEqual(invoice["cgst"], 90.0)
        self.assertEqual(invoice["sgst"], 90.0)
        self.assertEqual(analysis["field_sources"]["cgst"]["page_number"], 1)

    def test_eway_bill_is_supporting_document_and_not_an_invoice_copy(self):
        invoice = invoice_page()
        eway = page_lines(2, [
            "E-Way Bill", "E-Way Bill Number: 181000123456", "Vehicle Number: TN09AB1234",
            "Invoice Number: INV-1001", "Transporter details",
        ])
        analysis = analyze_document_pages(invoice + eway)

        self.assertEqual(analysis["pages"][1]["document_type"], "eway_bill")
        self.assertEqual(len(analysis["invoice_groups"]), 1)
        self.assertEqual(len(analysis["copy_groups"]), 1)
        self.assertEqual(analysis["supporting_documents"][0]["eway_bill_number"], "181000123456")
        self.assertEqual(analysis["supporting_documents"][0]["vehicle_number"], "TN09AB1234")

    def test_invoice_heading_and_tax_structure_win_over_an_eway_reference(self):
        lines = invoice_page(
            copy="Original for Recipient",
            extra=(
                "E-Way Bill Number: 181000123456",
                "Vehicle Number: TN09AB1234",
                "Taxable Value: 1,000.00",
                "CGST: 90.00",
                "SGST: 90.00",
            ),
        )
        analysis = analyze_document_pages(lines)

        self.assertEqual(analysis["pages"][0]["document_type"], "tax_invoice")
        self.assertEqual(analysis["pages"][0]["eway_bill_number"], "181000123456")
        self.assertEqual(analysis["pages"][0]["vehicle_number"], "TN09AB1234")
        self.assertIn("invoice heading", analysis["pages"][0]["classification_evidence"]["invoice_signals"])

    def test_eway_heading_stays_supporting_when_it_also_lists_invoice_identity(self):
        lines = page_lines(1, [
            "E-Way Bill",
            "E-Way Bill Number: 181000123456",
            "Invoice Number: INV-1001",
            f"Supplier GSTIN: {VENDOR_GSTIN}",
            f"Recipient GSTIN: {BUYER_GSTIN}",
            "Part A",
            "Valid Until: 28-11-2026",
            "Transporter ID: TRANS-44",
        ])
        analysis = analyze_document_pages(lines)

        self.assertEqual(analysis["pages"][0]["document_type"], "eway_bill")
        self.assertEqual(analysis["pages"][0]["invoice_number"], "INV-1001")
        self.assertEqual(analysis["invoice_groups"], [])
        self.assertEqual(analysis["supporting_documents"][0]["eway_bill_number"], "181000123456")

    def test_six_page_invoice_copies_mixed_with_three_eway_pages(self):
        invoice_copies = []
        for page_number, copy_type, confidence in (
            (1, "Original for Recipient", 0.66),
            (3, "Duplicate for Transporter", 0.98),
            (5, "Triplicate for Supplier", 0.82),
        ):
            lines = invoice_page(copy=copy_type, confidence=confidence)
            invoice_copies.extend({**line, "page_number": page_number} for line in lines)

        eway_pages = []
        for page_number, eway_number in ((2, "181000123456"), (4, "181000123457"), (6, "181000123458")):
            eway_pages.extend(page_lines(page_number, [
                "E-Way Bill",
                f"E-Way Bill Number: {eway_number}",
                "Invoice Number: INV-1001",
                f"Supplier GSTIN: {VENDOR_GSTIN}",
                f"Recipient GSTIN: {BUYER_GSTIN}",
                "Valid Until: 28-11-2026",
                "Part B",
                "Vehicle Number: TN09AB1234",
            ]))

        mixed_lines = sorted(invoice_copies + eway_pages, key=lambda line: line["page_number"])
        analysis = analyze_document_pages(mixed_lines)

        self.assertEqual(
            [page["document_type"] for page in analysis["pages"]],
            ["tax_invoice", "eway_bill", "tax_invoice", "eway_bill", "tax_invoice", "eway_bill"],
        )
        self.assertEqual(len(analysis["invoice_groups"]), 1)
        self.assertEqual(len(analysis["copy_groups"]), 3)
        self.assertEqual(analysis["invoice_groups"][0]["page_numbers"], [1, 3, 5])
        self.assertEqual([page["page_number"] for page in analysis["supporting_documents"]], [2, 4, 6])
        self.assertEqual(analysis["primary_copy_group_id"], "invoice-1-duplicate")
        self.assertEqual(analysis["extraction_page_numbers"], [3])
        selected_text = "\n".join(line["text"] for line in select_extraction_lines(mixed_lines, analysis))
        self.assertNotIn("E-Way Bill Number", selected_text)

    def test_mixed_invoice_and_eway_signals_without_a_clear_heading_require_review(self):
        lines = page_lines(1, [
            "E-Way Bill Number: 181000123456",
            "Invoice Number: INV-1001",
            f"GSTIN: {VENDOR_GSTIN}",
        ])
        analysis = analyze_document_pages(lines)
        page = analysis["pages"][0]

        self.assertEqual(page["document_type"], "unknown_or_unreadable")
        self.assertEqual(page["candidate_type"], "tax_invoice")
        self.assertTrue(analysis["review_required"])
        self.assertTrue(any("ambiguous" in warning for warning in analysis["warnings"]))

    def test_eway_bill_with_invoice_number_and_gstin_is_not_an_invoice_candidate(self):
        lines = page_lines(1, [
            "E-Way Bill",
            "E-Way Bill Number: 181000123456",
            "Invoice Number: INV-1001",
            f"Supplier GSTIN: {VENDOR_GSTIN}",
            "Part A",
            "Validity: 24 hours",
        ])
        analysis = analyze_document_pages(lines)

        self.assertFalse(any(page.get("candidate_type") for page in analysis["pages"]))
        self.assertFalse(analysis["multiple_invoices_detected"])
        self.assertEqual(analysis["pages"][0]["document_type"], "eway_bill")

    def test_purchase_order_and_delivery_challan_are_classified_separately(self):
        lines = page_lines(1, ["Purchase Order Number: PO-2026-19", "Vendor: Northwind Supplies"])
        lines += page_lines(2, ["Delivery Challan", "Dispatch number: DN-22"])
        analysis = analyze_document_pages(lines)

        self.assertEqual([page["document_type"] for page in analysis["pages"]], ["purchase_order", "delivery_challan"])
        self.assertEqual(analysis["invoice_groups"], [])

    def test_unknown_unreadable_page_is_visible_and_requires_review(self):
        lines = page_lines(1, ["TAX INVOICE", "Invoice Number: INV-1001", "Grand Total: 1180.00"])
        lines += [{"text": "--- Page 2 ---", "confidence": 1.0, "page_number": 2, "page_marker": True}]
        analysis = analyze_document_pages(lines)

        self.assertEqual(analysis["page_count"], 2)
        self.assertEqual(analysis["pages"][1]["document_type"], "unknown_or_unreadable")
        self.assertTrue(any("Page 2" in warning for warning in analysis["warnings"]))
        self.assertTrue(analysis["review_required"])


if __name__ == "__main__":
    unittest.main()
