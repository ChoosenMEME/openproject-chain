"""Deterministic domain validation for Task 1B feedback analysis."""

from __future__ import annotations

from openproject_chain.schemas.feedback import (
    FeedbackAnalysisResult,
    FeedbackValidationIssue,
    FeedbackValidationReport,
    ProjectContext,
)


class DomainFeedbackValidator:
    """Validates LLM-generated ChangeProposals against live OpenProject context."""

    def __init__(self, remaining_budget_hours: float = 240.0) -> None:
        if remaining_budget_hours <= 0:
            raise ValueError("remaining_budget_hours must be > 0.")
        self.remaining_budget_hours = remaining_budget_hours

    def validate(
        self,
        result: FeedbackAnalysisResult,
        context: ProjectContext,
    ) -> FeedbackValidationReport:
        """Run all 5 deterministic domain checks on a FeedbackAnalysisResult."""
        issues: list[FeedbackValidationIssue] = []

        wp_by_id = {wp.id: wp for wp in context.work_packages}
        comment_by_id = {comment.id: comment for comment in context.comments}
        covered_comment_ids: set[int] = set()

        for idx, proposal in enumerate(result.proposals):
            if proposal.source_comment_id not in comment_by_id:
                issues.append(
                    FeedbackValidationIssue(
                        code="UNKNOWN_COMMENT_ID",
                        severity="error",
                        message=(
                            f"Proposal #{idx + 1} references unknown comment_id "
                            f"{proposal.source_comment_id}."
                        ),
                        proposal_index=idx,
                        comment_id=proposal.source_comment_id,
                    )
                )
            else:
                covered_comment_ids.add(proposal.source_comment_id)

            target_id = proposal.target_work_package_id
            if target_id is not None:
                target_wp = wp_by_id.get(target_id)
                if target_wp is None:
                    issues.append(
                        FeedbackValidationIssue(
                            code="UNKNOWN_WORK_PACKAGE_ID",
                            severity="error",
                            message=(
                                f"Proposal #{idx + 1} references unknown work_package_id "
                                f"{target_id}."
                            ),
                            proposal_index=idx,
                            work_package_id=target_id,
                        )
                    )
                elif target_wp.is_closed and proposal.action != "ignore":
                    issues.append(
                        FeedbackValidationIssue(
                            code="TARGET_ALREADY_CLOSED",
                            severity="warning",
                            message=(
                                f"Target work package {target_id} ({target_wp.title}) is already "
                                f"closed; consider creating a follow-up task instead of updating."
                            ),
                            proposal_index=idx,
                            work_package_id=target_id,
                        )
                    )

        for comment in context.comments:
            if comment.id not in covered_comment_ids:
                issues.append(
                    FeedbackValidationIssue(
                        code="UNCOVERED_COMMENT",
                        severity="warning",
                        message=(
                            f"Comment {comment.id} on work package {comment.work_package_id} "
                            f"is not covered by any proposal."
                        ),
                        comment_id=comment.id,
                        work_package_id=comment.work_package_id,
                    )
                )

        current_open_effort_hours = round(
            sum(wp.estimated_hours for wp in context.work_packages if not wp.is_closed),
            2,
        )
        total_proposed_effort_hours = result.total_proposed_effort_hours
        if current_open_effort_hours + total_proposed_effort_hours > self.remaining_budget_hours:
            issues.append(
                FeedbackValidationIssue(
                    code="EFFORT_EXCEEDS_BUDGET",
                    severity="warning",
                    message=(
                        f"Open effort ({current_open_effort_hours}h) plus proposed effort "
                        f"({total_proposed_effort_hours}h) exceeds remaining budget of "
                        f"{self.remaining_budget_hours}h."
                    ),
                )
            )

        is_valid = not any(issue.severity == "error" for issue in issues)
        return FeedbackValidationReport(
            is_valid=is_valid,
            issues=issues,
            total_proposed_effort_hours=total_proposed_effort_hours,
            current_open_effort_hours=current_open_effort_hours,
            remaining_budget_hours=self.remaining_budget_hours,
        )


def validate_feedback_result(
    result: FeedbackAnalysisResult,
    context: ProjectContext,
    remaining_budget_hours: float = 240.0,
) -> FeedbackValidationReport:
    """Convenience wrapper for validating Task 1B feedback analysis results."""
    return DomainFeedbackValidator(remaining_budget_hours=remaining_budget_hours).validate(
        result, context
    )
