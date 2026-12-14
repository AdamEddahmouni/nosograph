"""ATOPIC_DERMATITIS disease configuration."""

PIPELINE_LABEL = "ATOPIC_DERMATITIS"
DEFAULT_SAMPLE_SIZE = 50

# Minimal symptom list
# Source: HPOA (HPO release 2026-06-23); disease annotation MONDO:0004980.
# Phenotype labels are reproduced verbatim from positive HPO annotations.
# Attribution: Human Phenotype Ontology Consortium.
# Citation: Köhler S, et al. The Human Phenotype Ontology project. Nucleic Acids Res.
# 2014;42(D1):D966-D974. doi:10.1093/nar/gkt1026.
# HPO license and use terms: https://human-phenotype-ontology.github.io/license.html
SYMPTOMS = [
    "Abnormality of metabolism/homeostasis",
    "Allergic rhinitis",
    "Asthma",
    "Atopic dermatitis",
    "Cataract",
    "Conjunctivitis",
    "Dry skin",
    "Eczematoid dermatitis",
    "Facial erythema",
    "Flexural lichenification",
    "Food intolerance",
    "Ichthyosis",
    "Infra-orbital fold",
    "Keratoconus",
    "Keratosis pilaris",
]

PUBMED_QUERIES = []
TRIAL_QUERY = "ATOPIC_DERMATITIS"
GWAS_SEARCH_TERMS = []

CAR_T_SCORES = {
    "atopic_dermatitis_cat1": ["GENE1", "GENE2"],
    "atopic_dermatitis_cat2": ["GENE3", "GENE4"],
    "atopic_dermatitis_cat3": ["GENE5"],
    "atopic_dermatitis_cat4": ["GENE6", "GENE7", "GENE8"],
    "atopic_dermatitis_cat5": ["GENE9"],
}
DRUG_SAFETY_RISK = {
    "high_risk": ["drugA", "drugB"],
    "moderate_risk": ["drugC", "drugD"],
    "low_risk": ["drugE"],
}
DISEASE_SPECIFIC_RISK = DRUG_SAFETY_RISK
DRUG_INDUCED_LUPUS_RISK = DRUG_SAFETY_RISK

SCREENING_PROFILE = {}
