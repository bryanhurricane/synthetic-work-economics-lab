"""Handoff 1 contracts and deterministic rules for the invoice experiment."""

from .contracts import (
    CONTRACT_VERSION,
    Applicability,
    Decision,
    EscalationReason,
    FieldClassification,
    FieldState,
    FinancialExposure,
    EventLog,
    DatasetManifest,
    FIELD_REGISTRY,
    field_registry_contract,
    FieldSpec,
    InvoiceInput,
    Outcome,
    ReferenceAnswer,
    WorkflowOutput,
)
from .rules import (
    BUSINESS_RULE_VERSION,
    MATCHING_SPECIFICATION,
    RuleEvaluation,
    evaluate_invoice,
    calculate_financial_exposure,
    classify_disposition,
)
from .workflows import AgentAssistedWorkflow, AgentExecution, ManualWorkflow, RetryPolicy, WorkflowRun, output_from_evaluation
from .freeze import build_freeze_candidate
from .scoring import ScoredCase, score_workflow_output, scoring_explanation
from .measurement import CaseMeasurement, reconstruct_measurement, workflow_cost
from .integrity import canonical_json_bytes, randomized_order, sha256_commitment, verify_commitment, SealedArtifact, seal_artifact, verify_sealed_artifact
from .practice import load_practice_invoices, load_practice_references, practice_case_ids
from .matching import deterministic_match, exception_complexity, matching_attributes_match
from .ollama_workflow import OllamaAgentExecutor
from .measurement import LocalComputeCostAssumptions
from .economics import BatchEconomicSummary, BreakEvenAnalysis, summarize_batch, summarize_attempts, reconstruct_session_economics, three_category_break_even
from .workbench import DecisionRecord, ExecutionAttemptRecord, SessionDeletionEligibility, SessionDeletionResult, WorkbenchSession, WorkbenchStore, new_session, now_utc, verify_session_evidence
from .pricing import ILLUSTRATIVE_RATES, illustrative_profile
from .results import CaseResult, derived_measurement_export, reconstruct_case_result, reconstruct_session_results
from .verification import ValidationCheck, ValidationReport, validation_invoice_from_output, validate_workflow_output, validation_report_from_dict
from .grounding import GroundingFinding, GroundingReport, ground_workflow_output, grounding_report_from_dict
from .contracts import contract_from_dict, contract_to_dict, validate_evaluation_manifest
from .evaluation_generation import EvaluationRecipe, GeneratedPopulation, generate_authorized_population, generate_development_fixture_population, load_authored_recipe_file
from .evaluation_lifecycle import EvaluationCoordinator, EvaluationLifecycle, EvaluationStore, LifecycleError, LifecycleStage, RESEARCH_DECISIONS, RESEARCH_DECISION_GUIDANCE
from .evaluation_runtime import ControlledCaseView, ControlledWorkflowRunner
from .evaluation_configuration import collect_frozen_configuration
from .dependency_lock import verify_dependency_lock

__all__ = [
    "CONTRACT_VERSION", "Applicability", "Decision", "EscalationReason",
    "FieldClassification", "FieldState", "FieldSpec", "FIELD_REGISTRY", "FinancialExposure", "EventLog", "DatasetManifest", "InvoiceInput",
    "Outcome", "ReferenceAnswer", "WorkflowOutput", "BUSINESS_RULE_VERSION",
    "MATCHING_SPECIFICATION", "RuleEvaluation", "evaluate_invoice",
    "calculate_financial_exposure", "classify_disposition", "contract_from_dict", "contract_to_dict", "validate_evaluation_manifest",
    "AgentAssistedWorkflow", "AgentExecution", "ManualWorkflow", "RetryPolicy", "WorkflowRun", "build_freeze_candidate", "output_from_evaluation",
    "ScoredCase", "score_workflow_output", "scoring_explanation", "CaseMeasurement", "reconstruct_measurement", "workflow_cost",
    "canonical_json_bytes", "randomized_order", "sha256_commitment", "verify_commitment", "SealedArtifact", "seal_artifact", "verify_sealed_artifact",
    "load_practice_invoices", "load_practice_references", "practice_case_ids",
    "deterministic_match", "exception_complexity", "matching_attributes_match",
    "OllamaAgentExecutor", "LocalComputeCostAssumptions", "BatchEconomicSummary", "BreakEvenAnalysis", "summarize_batch", "summarize_attempts", "reconstruct_session_economics", "three_category_break_even",
    "DecisionRecord", "ExecutionAttemptRecord", "SessionDeletionEligibility", "SessionDeletionResult", "WorkbenchSession", "WorkbenchStore", "new_session", "now_utc",
    "verify_session_evidence",
    "ILLUSTRATIVE_RATES", "illustrative_profile",
    "CaseResult", "derived_measurement_export", "reconstruct_case_result", "reconstruct_session_results",
    "field_registry_contract",
    "ValidationCheck", "ValidationReport", "validation_invoice_from_output", "validate_workflow_output", "validation_report_from_dict",
    "GroundingFinding", "GroundingReport", "ground_workflow_output", "grounding_report_from_dict",
    "EvaluationRecipe", "GeneratedPopulation", "generate_authorized_population", "generate_development_fixture_population", "load_authored_recipe_file",
    "EvaluationCoordinator", "EvaluationLifecycle", "EvaluationStore", "LifecycleError", "LifecycleStage", "RESEARCH_DECISIONS", "RESEARCH_DECISION_GUIDANCE",
    "ControlledCaseView", "ControlledWorkflowRunner",
    "collect_frozen_configuration",
    "verify_dependency_lock",
]
