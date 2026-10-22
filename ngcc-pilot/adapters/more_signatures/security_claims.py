"""Claims read from the hashed official submission; no NIST certification inferred."""

CLAIMS = {
    "GreatWall": {
        "claimed_security_bits": 128,
        "claimed_quantum_security_bits": 68,
        "security_claim_evidence": [
            {
                "archive_member": "Algorithm specifications/The GreatWall Signature Scheme.pdf",
                "pdf_page": 31,
                "location": "Table 3, GreatWall-128 row",
                "quote": "GreatWall-128 137 Level 1 128 68",
                "meaning": "Table columns state classical 128 bits and quantum 68 bits.",
            },
            {
                "archive_member": "Algorithm specifications/Clarification4GreatWall.pdf",
                "pdf_page": 1,
                "location": "Table 1 and profile clarification",
                "quote": "GreatWall-128 Additional variant",
                "meaning": "The clarification excludes 128 from the three evaluation levels; 128F uses the same cryptographic variant as 128S. No NIST level is claimed here.",
            },
        ],
    },
    "Rhyme": {
        "claimed_security_bits": 128,
        "claimed_quantum_security_bits": None,
        "security_claim_evidence": [
            {
                "archive_member": "Implementations and Test_Vectors/README.md",
                "location": "Supported security levels table; Level 128 row",
                "quote": "| 128 | 128-bit | 256 | 3329 | 2 | 3 |",
                "meaning": "The column heading is Classical Security.",
            },
        ],
    },
    "Lynxer": {
        "claimed_security_bits": 160,
        "claimed_quantum_security_bits": 80,
        "security_claim_evidence": [
            {
                "archive_member": "Algorithm specifications.pdf",
                "pdf_page": 53,
                "location": "Section 6.1, Classical and Quantum Security Levels",
                "quote": "target 160-bit classical security in the first parameter set, namely, Lynxer-160",
                "meaning": "The section explicitly associates Lynxer-160 with the 80-bit quantum target. Page 68 reports NIST level N/A for the 160-bit row.",
            },
        ],
    },
    "ReSolveD-alpha": {
        "claimed_security_bits": 128,
        "claimed_quantum_security_bits": 80,
        "security_claim_evidence": [
            {
                "archive_member": "Algorithm specifications/Algorithm specifications Addition.pdf",
                "pdf_page": 1,
                "location": "Printed page 133, Table 24, ReSolveD-alpha-160f row",
                "quote": "ReSolveD-alpha-160f: Quantum 80; Classical 128",
                "meaning": "Conservative NGCC target from the official supplement; the main specification page 52 targets 160 classical bits, not a NIST category.",
            },
        ],
    },
    "shuttle": {
        "claimed_security_bits": 128,
        "claimed_quantum_security_bits": None,
        "security_claim_evidence": [
            {
                "archive_member": "Implementation codes and test vectors/Shuttle 算法实现源代码及测试向量/Implementations/Reference_Implementation/SHUTTLE-128/params.h",
                "line": 43,
                "quote": "# define LAMBDA 128 /* tab:suf-parameters: security level */",
                "meaning": "The SHUTTLE_MODE=128 branch explicitly declares the security parameter; line 8 identifies SHUTTLE-128 with lambda=128.",
            },
        ],
    },
}


def apply_claim(row: dict) -> None:
    claim = CLAIMS.get(row["family"])
    if claim is None:
        return
    row.update(claim)
    row.update(
        nist_level=None,
        oqs_level=1,
        security_level_basis="claim_floor_mapping",
        security_level_mapping_note="Provider level 1 is a conservative engineering floor from an explicit classical claim of at least 128 bits; it is not an official NIST category or certification.",
    )
