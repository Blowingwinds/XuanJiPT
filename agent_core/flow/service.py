"""Application use cases for durable natural-language Flows."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from threading import RLock
from typing import Any, Iterable, Protocol
from uuid import NAMESPACE_URL, uuid5

from .events import PersistentEventSink
from .input import (
    FlowInputAnalysis,
    NaturalLanguageInputAdapter,
    NormalizedIntent,
    ScopeQuality,
    normalize_targets,
)
from .memory import FlowMemoryImporter
from .models import (
    ApprovalDecision,
    ApprovalRequest,
    ApprovalStatus,
    Flow,
    FlowInput,
    FlowStatus,
    FlowSubmission,
    FlowTaskRequest,
    InputStatus,
    InputType,
    NewFlowEvent,
    PendingQuestion,
    QuestionKind,
    QuestionStatus,
    ResumeTaskContext,
    Task,
    TaskStatus,
    new_id,
    public_serialize,
    utc_now,
)
from .store import FlowStore, UnitOfWork
from agent_core.dag_patch_validator import validate_dag_patch_proposal


class FlowServiceError(RuntimeError):
    pass


class ApprovalResolutionError(FlowServiceError):
    pass


class ScopeAmendmentError(FlowServiceError):
    pass


class TaskHandoff(Protocol):
    def start_task(self, request) -> Any:
        ...

    def inspect(self, thread_id: str) -> dict[str, Any]:
        ...

    def resume_task(
        self,
        context: ResumeTaskContext,
        decisions: list[ApprovalDecision],
    ) -> Any:
        ...


class FlowService:
    """Serialize per-Flow mutations and hand committed work to Stage 6."""

    def __init__(
        self,
        store: FlowStore,
        input_adapter: NaturalLanguageInputAdapter,
        *,
        event_sink: PersistentEventSink | None = None,
        task_handoff: TaskHandoff,
        memory_importer: FlowMemoryImporter | None = None,
        sandbox_service: Any | None = None,
    ) -> None:
        self.store = store
        self.input_adapter = input_adapter
        self.event_sink = event_sink
        self.task_handoff = task_handoff
        self.memory_importer = memory_importer or FlowMemoryImporter()
        self.sandbox_service = sandbox_service
        self._locks_guard = RLock()
        self._flow_locks: dict[str, RLock] = {}

    def create_flow(
        self,
        raw_text: str,
        *,
        idempotency_key: str,
        default_provider: str | None = None,
        authorized_scope: Iterable[str] | None = None,
    ) -> FlowSubmission:
        raw_text = _required(raw_text, "raw_text")
        idempotency_key = _required(idempotency_key, "idempotency_key")
        bound_scope = normalize_targets(tuple(authorized_scope or ()))
        flow_id = _stable_id("flow", idempotency_key)
        input_id = _stable_id("input", f"{flow_id}:{idempotency_key}")
        task_id = new_id("task")
        thread_id = new_id("thread")

        with self._flow_lock(flow_id):
            with self.store.unit_of_work() as uow:
                existing_flow = uow.flows.get(flow_id)
                if existing_flow is not None:
                    existing_input = uow.inputs.get_by_idempotency(
                        flow_id,
                        idempotency_key,
                    )
                    if existing_input is None:
                        raise FlowServiceError(
                            "idempotent Flow exists without its origin input"
                        )
                    return self._submission(uow, existing_flow, existing_input)

                flow = Flow(
                    id=flow_id,
                    title=_initial_title(raw_text),
                    default_provider=default_provider,
                    authorized_scope=bound_scope,
                )
                flow_input = FlowInput(
                    id=input_id,
                    flow_id=flow.id,
                    input_type=InputType.TASK_REQUEST,
                    raw_text=raw_text,
                    status=InputStatus.RECEIVED,
                    idempotency_key=idempotency_key,
                )
                uow.flows.add(flow)
                uow.inputs.add(flow_input)
                flow = self._record_events(
                    uow,
                    flow,
                    (
                        NewFlowEvent(
                            flow_id=flow.id,
                            input_id=flow_input.id,
                            event_type="flow.created",
                            payload={
                                "title": flow.title,
                                "authorized_scope": list(bound_scope),
                            },
                        ),
                        NewFlowEvent(
                            flow_id=flow.id,
                            input_id=flow_input.id,
                            event_type="input.received",
                            payload={"input_type": flow_input.input_type.value},
                        ),
                    ),
                )
            self._publish(uow)

            return self._analyze_and_finalize(
                flow_id=flow.id,
                input_id=flow_input.id,
                task_id=task_id,
                thread_id=thread_id,
                pending_question_id=None,
            )

    def submit_input(
        self,
        flow_id: str,
        raw_text: str,
        *,
        idempotency_key: str,
    ) -> FlowSubmission:
        return self._submit_input(
            flow_id,
            raw_text,
            idempotency_key=idempotency_key,
            expected_question_id=None,
        )

    def answer_question(
        self,
        flow_id: str,
        question_id: str,
        raw_text: str,
        *,
        idempotency_key: str,
    ) -> FlowSubmission:
        return self._submit_input(
            flow_id,
            raw_text,
            idempotency_key=idempotency_key,
            expected_question_id=_required(question_id, "question_id"),
        )

    def consume_claimed_input(
        self,
        flow_id: str,
        input_id: str,
    ) -> FlowSubmission:
        """Turn one CAS-claimed queued input into the Flow's next Task."""

        flow_id = _required(flow_id, "flow_id")
        input_id = _required(input_id, "input_id")
        with self._flow_lock(flow_id):
            with self.store.unit_of_work() as uow:
                flow = uow.flows.require(flow_id)
                flow_input = uow.inputs.require(input_id)
                if flow_input.flow_id != flow.id:
                    raise FlowServiceError("claimed input does not belong to Flow")
                if flow_input.task_id is not None:
                    return self._submission(uow, flow, flow_input)
                if flow_input.status is not InputStatus.PROCESSING:
                    raise FlowServiceError("queued input has not been claimed")
                if uow.tasks.active_for_flow(flow.id) is not None:
                    raise FlowServiceError("Flow already has an active Task")
            return self._analyze_and_finalize(
                flow_id=flow.id,
                input_id=flow_input.id,
                task_id=new_id("task"),
                thread_id=new_id("thread"),
                pending_question_id=None,
            )

    def resolve_approval(
        self,
        flow_id: str,
        approval_id: str,
        decisions: Iterable[ApprovalDecision],
        *,
        truth_version: int,
    ) -> ApprovalRequest:
        flow_id = _required(flow_id, "flow_id")
        approval_id = _required(approval_id, "approval_id")
        decisions = list(decisions)

        with self._flow_lock(flow_id):
            with self.store.unit_of_work() as uow:
                flow = uow.flows.require(flow_id)
                approval = uow.approvals.require(approval_id)
                task = uow.tasks.require(approval.task_id)
            self._validate_approval(
                flow,
                task,
                approval,
                decisions,
                truth_version=truth_version,
            )

            checkpoint = self.task_handoff.inspect(task.thread_id)
            self._validate_checkpoint(approval, task, checkpoint)

            with self.store.unit_of_work() as uow:
                flow = uow.flows.require(flow_id)
                current = uow.approvals.require(approval_id)
                task = uow.tasks.require(current.task_id)
                self._validate_approval(
                    flow,
                    task,
                    current,
                    decisions,
                    truth_version=truth_version,
                )
                now = utc_now()
                resolution = (
                    ApprovalStatus.APPROVED
                    if all(item.decision == "approved" for item in decisions)
                    else ApprovalStatus.REJECTED
                )
                resolved = replace(
                    current,
                    status=resolution,
                    decision_snapshot={
                        "decisions": [public_serialize(item) for item in decisions]
                    },
                    resolved_at=now,
                )
                uow.approvals.save(resolved)
                running_task = replace(
                    task,
                    status=TaskStatus.RUNNING,
                    started_at=task.started_at or now,
                    updated_at=now,
                )
                uow.tasks.save(running_task)
                running_flow = replace(
                    flow,
                    status=FlowStatus.RUNNING,
                    active_task_id=task.id,
                    updated_at=now,
                    finished_at=None,
                )
                running_flow = self._record_events(
                    uow,
                    running_flow,
                    (
                        NewFlowEvent(
                            flow_id=flow.id,
                            task_id=task.id,
                            event_type="approval.resolved",
                            payload={
                                "approval_request_id": resolved.id,
                                "status": resolved.status.value,
                                "truth_version": resolved.truth_version,
                                "action_ids": list(resolved.action_ids),
                            },
                        ),
                        NewFlowEvent(
                            flow_id=flow.id,
                            task_id=task.id,
                            event_type="flow.status_changed",
                            payload={
                                "from": flow.status.value,
                                "to": FlowStatus.RUNNING.value,
                            },
                        ),
                    ),
                )
            self._publish(uow)

            context = ResumeTaskContext(
                flow_id=flow_id,
                task_id=task.id,
                thread_id=task.thread_id,
                approval_request_id=resolved.id,
                truth_version=resolved.truth_version,
                run_attempt=task.run_attempt,
            )
            self.task_handoff.resume_task(context, decisions)
            return resolved

    def amend_scope(
        self,
        flow_id: str,
        question_id: str,
        proposed_roots: Iterable[str],
        *,
        confirmed: bool,
        idempotency_key: str,
    ) -> FlowSubmission:
        flow_id = _required(flow_id, "flow_id")
        question_id = _required(question_id, "question_id")
        idempotency_key = _required(idempotency_key, "idempotency_key")
        try:
            proposed = normalize_targets(tuple(proposed_roots))
        except ValueError as exc:
            raise ScopeAmendmentError("scope amendment contains an invalid root") from exc
        if not proposed:
            raise ScopeAmendmentError("scope amendment roots are required")
        input_id = new_id("input")
        task_id = new_id("task")
        thread_id = new_id("thread")

        with self._flow_lock(flow_id):
            with self.store.unit_of_work() as uow:
                flow = uow.flows.require(flow_id)
                duplicate = uow.inputs.get_by_idempotency(flow_id, idempotency_key)
                if duplicate is not None:
                    return self._submission(uow, flow, duplicate)
                question = uow.questions.require(question_id)
                if question.flow_id != flow.id or question.status is not QuestionStatus.PENDING:
                    raise ScopeAmendmentError("scope question is not pending for this Flow")
                if question.kind is not QuestionKind.SCOPE_EXPANSION_CONFIRMATION:
                    raise ScopeAmendmentError("question is not a scope expansion request")
                try:
                    expected = normalize_targets(
                        tuple(question.expected_answer_schema.get("proposed_roots") or ())
                    )
                except ValueError as exc:
                    raise ScopeAmendmentError(
                        "scope question contains invalid proposed roots"
                    ) from exc
                if proposed != expected:
                    raise ScopeAmendmentError(
                        "scope amendment roots do not match the pending question"
                    )

                amendment = FlowInput(
                    id=input_id,
                    flow_id=flow.id,
                    input_type=InputType.SCOPE_AMENDMENT,
                    raw_text="scope amendment: " + ", ".join(proposed),
                    status=InputStatus.RECEIVED,
                    idempotency_key=idempotency_key,
                    question_id=question.id,
                    resource_ids=proposed,
                )
                uow.inputs.add(amendment)
                now = utc_now()
                amendment = replace(
                    amendment,
                    status=InputStatus.ANSWERED,
                    processed_at=now,
                )
                uow.inputs.save(amendment)
                answered_question = replace(
                    question,
                    status=(
                        QuestionStatus.ANSWERED
                        if confirmed
                        else QuestionStatus.CANCELLED
                    ),
                    answer_input_id=amendment.id,
                    answered_at=now,
                )
                uow.questions.save(answered_question)
                next_status = FlowStatus.WAITING_INPUT
                authorized_scope = flow.authorized_scope
                if confirmed:
                    authorized_scope = tuple(
                        dict.fromkeys((*flow.authorized_scope, *proposed))
                    )
                amended_flow = replace(
                    flow,
                    status=next_status,
                    active_task_id=None,
                    authorized_scope=authorized_scope,
                    updated_at=now,
                    finished_at=None,
                )
                amended_flow = self._record_events(
                    uow,
                    amended_flow,
                    (
                        NewFlowEvent(
                            flow_id=flow.id,
                            input_id=amendment.id,
                            event_type="input.received",
                            payload={"input_type": InputType.SCOPE_AMENDMENT.value},
                        ),
                        NewFlowEvent(
                            flow_id=flow.id,
                            input_id=amendment.id,
                            event_type="question.answered",
                            payload={
                                "question_id": question.id,
                                "confirmed": bool(confirmed),
                                "proposed_roots": list(proposed),
                            },
                        ),
                        NewFlowEvent(
                            flow_id=flow.id,
                            input_id=amendment.id,
                            event_type="input.accepted",
                            payload={"question_id": question.id},
                        ),
                        NewFlowEvent(
                            flow_id=flow.id,
                            event_type="flow.status_changed",
                            payload={
                                "from": flow.status.value,
                                "to": next_status.value,
                                "scope_amendment_confirmed": bool(confirmed),
                            },
                        ),
                    ),
                )

                if not confirmed:
                    result = FlowSubmission(
                        flow_id=flow.id,
                        question_id=question.id,
                        status=amended_flow.status.value,
                        accepted_input_id=amendment.id,
                        last_committed_event_sequence=(
                            amended_flow.last_event_sequence
                        ),
                    )
                    handoff_request = None
                else:
                    origin = next(
                        (
                            item
                            for item in uow.inputs.list_for_flow(flow.id)
                            if item.id != amendment.id
                            and item.question_id == question.id
                            and item.input_type is InputType.TASK_REQUEST
                        ),
                        None,
                    )
                    if origin is None or origin.normalized_intent is None:
                        raise ScopeAmendmentError(
                            "scope question has no resumable origin request"
                        )
                    normalized = _normalized_from_snapshot(
                        origin.raw_text,
                        origin.normalized_intent,
                    )
                    memory = uow.memory.latest_for_flow(flow.id)
                    memory_context = self.memory_importer.import_context(
                        memory,
                        authorized_scope=authorized_scope,
                    )
                    request = FlowTaskRequest(
                        flow_id=flow.id,
                        task_id=task_id,
                        input_id=origin.id,
                        thread_id=thread_id,
                        raw_text=origin.raw_text,
                        goal=normalized.goal,
                        intent=(
                            normalized.assessment_intent
                            or "basic_security_assessment"
                        ),
                        authorized_scope=authorized_scope,
                        constraints=normalized.constraints,
                        memory_context=memory_context,
                        memory_version=amended_flow.memory_version,
                        model_provider=amended_flow.default_provider,
                        intent_class=normalized.intent_class,
                    )
                    result, amended_flow, handoff_request = self._create_task(
                        uow,
                        amended_flow,
                        origin,
                        FlowInputAnalysis(
                            normalized_intent=normalized,
                            task_request=request,
                        ),
                        None,
                    )
                    amendment = replace(
                        amendment,
                        task_id=result.task_id,
                    )
                    uow.inputs.save(amendment)
                    result = replace(result, accepted_input_id=amendment.id)
            self._publish(uow)
            if handoff_request is not None:
                self.task_handoff.start_task(handoff_request)
            return replace(
                result,
                last_committed_event_sequence=amended_flow.last_event_sequence,
            )

    def status(self, flow_id: str) -> dict[str, Any]:
        flow_id = _required(flow_id, "flow_id")
        with self._flow_lock(flow_id):
            with self.store.unit_of_work() as uow:
                flow = uow.flows.require(flow_id)
                pending_question = uow.questions.pending_for_flow(flow_id)
                pending_approval = uow.approvals.pending_for_flow(flow_id)
                memory = uow.memory.latest_for_flow(flow_id)
                return public_serialize(
                    {
                        "flow": flow,
                        "tasks": [
                            {
                                "id": task.id,
                                "flow_id": task.flow_id,
                                "origin_input_id": task.origin_input_id,
                                "title": task.title,
                                "status": task.status,
                                "thread_id": task.thread_id,
                                "memory_version_read": task.memory_version_read,
                                "run_attempt": task.run_attempt,
                                "lease_owner": task.lease_owner,
                                "lease_expires_at": task.lease_expires_at,
                                "last_error_code": task.last_error_code,
                                "created_at": task.created_at,
                                "started_at": task.started_at,
                                "updated_at": task.updated_at,
                                "finished_at": task.finished_at,
                            }
                            for task in uow.tasks.list_for_flow(flow_id)
                        ],
                        "inputs": [
                            {
                                "id": item.id,
                                "flow_id": item.flow_id,
                                "task_id": item.task_id,
                                "question_id": item.question_id,
                                "input_type": item.input_type,
                                "status": item.status,
                                "resource_ids": item.resource_ids,
                                "queue_sequence": item.queue_sequence,
                                "error_code": item.error_code,
                                "created_at": item.created_at,
                                "processed_at": item.processed_at,
                            }
                            for item in uow.inputs.list_for_flow(flow_id)
                        ],
                        "pending_question": pending_question,
                        "pending_approval": pending_approval,
                        "memory": memory,
                    }
                )

    def stop(self, flow_id: str, *, reason: str) -> Flow:
        flow_id = _required(flow_id, "flow_id")
        reason = _required(reason, "reason")
        with self._flow_lock(flow_id):
            with self.store.unit_of_work() as uow:
                flow = uow.flows.require(flow_id)
                if flow.status in {
                    FlowStatus.STOPPED,
                    FlowStatus.FINISHED,
                    FlowStatus.FAILED,
                }:
                    self._stop_sandbox(flow_id)
                    self._cancel_execution_jobs(flow_id, reason)
                    return flow
                task = (
                    uow.tasks.get(flow.active_task_id)
                    if flow.active_task_id is not None
                    else None
                )
                now = utc_now()
                if task is None:
                    destination = FlowStatus.STOPPED
                else:
                    destination = FlowStatus.STOPPING
                    if task.status not in {
                        TaskStatus.STOPPING,
                        TaskStatus.STOPPED,
                        TaskStatus.FINISHED,
                        TaskStatus.FAILED,
                    }:
                        uow.tasks.save(
                            replace(task, status=TaskStatus.STOPPING, updated_at=now)
                        )
                stopped = replace(
                    flow,
                    status=destination,
                    active_task_id=task.id if task is not None else None,
                    updated_at=now,
                    finished_at=now if destination is FlowStatus.STOPPED else None,
                )
                stopped = self._record_events(
                    uow,
                    stopped,
                    (
                        NewFlowEvent(
                            flow_id=flow.id,
                            task_id=task.id if task is not None else None,
                            event_type="flow.status_changed",
                            payload={
                                "from": flow.status.value,
                                "to": destination.value,
                                "reason": reason,
                            },
                        ),
                    ),
                )
            self._publish(uow)
            self._stop_sandbox(flow_id)
            self._cancel_execution_jobs(flow_id, reason)
            return stopped

    def patch_subtasks(
        self,
        flow_id: str,
        task_id: str,
        proposal: dict[str, Any],
    ) -> dict[str, Any]:
        """Validate and persist a typed DAG patch request for the active Task."""

        flow_id = _required(flow_id, "flow_id")
        task_id = _required(task_id, "task_id")
        if not isinstance(proposal, dict) or proposal.get("type") != "dag_patch_proposal":
            raise FlowServiceError("proposal must be a dag_patch_proposal")
        with self._flow_lock(flow_id):
            with self.store.unit_of_work() as uow:
                flow = uow.flows.require(flow_id)
                task = uow.tasks.require(task_id)
                if task.flow_id != flow.id:
                    raise FlowServiceError("Task does not belong to current Flow")
                if flow.active_task_id != task.id:
                    raise FlowServiceError("DAG patches require the active Task")
                state = _task_runtime_state(task)
            if not state:
                try:
                    inspected = self.task_handoff.inspect(task.thread_id)
                except (KeyError, RuntimeError):
                    inspected = {}
                if isinstance(inspected, dict):
                    state = deepcopy(inspected)
            validation = validate_dag_patch_proposal(state, proposal)
            if not validation.valid:
                raise FlowServiceError("invalid DAG patch: " + "; ".join(validation.errors))

            with self.store.unit_of_work() as uow:
                flow = uow.flows.require(flow_id)
                task = uow.tasks.require(task_id)
                snapshot = deepcopy(task.request_snapshot)
                pending = list(snapshot.get("pending_dag_patch_proposals") or ())
                pending.append(deepcopy(proposal))
                snapshot["pending_dag_patch_proposals"] = pending
                uow.tasks.save(replace(task, request_snapshot=snapshot, updated_at=utc_now()))
                flow = self._record_events(
                    uow,
                    flow,
                    (
                        NewFlowEvent(
                            flow_id=flow.id,
                            task_id=task.id,
                            event_type="flow.subtasks_patch_requested",
                            payload={
                                "patch_count": len(proposal.get("patches") or ()),
                                "truth_version_used": proposal.get("truth_version_used"),
                            },
                        ),
                    ),
                )
            self._publish(uow)
            patch_task = getattr(self.task_handoff, "patch_task", None)
            if callable(patch_task):
                patch_task(
                    flow_id,
                    task_id,
                    deepcopy(proposal),
                    thread_id=task.thread_id,
                )
            return {
                "valid": True,
                "flow_id": flow_id,
                "task_id": task_id,
                "patch_count": len(proposal.get("patches") or ()),
                "last_committed_event_sequence": flow.last_event_sequence,
            }

    def _stop_sandbox(self, flow_id: str) -> None:
        if self.sandbox_service is not None:
            self.sandbox_service.stop(flow_id)

    def _cancel_execution_jobs(self, flow_id: str, reason: str) -> None:
        cancel_flow = getattr(self.task_handoff, "cancel_flow", None)
        if callable(cancel_flow):
            cancel_flow(flow_id, reason=reason)

    def _submit_input(
        self,
        flow_id: str,
        raw_text: str,
        *,
        idempotency_key: str,
        expected_question_id: str | None,
    ) -> FlowSubmission:
        flow_id = _required(flow_id, "flow_id")
        raw_text = _required(raw_text, "raw_text")
        idempotency_key = _required(idempotency_key, "idempotency_key")
        input_id = new_id("input")
        task_id = new_id("task")
        thread_id = new_id("thread")

        with self._flow_lock(flow_id):
            with self.store.unit_of_work() as uow:
                flow = uow.flows.require(flow_id)
                duplicate = uow.inputs.get_by_idempotency(flow_id, idempotency_key)
                if duplicate is not None:
                    return self._submission(uow, flow, duplicate)
                if flow.status is FlowStatus.FAILED:
                    raise FlowServiceError("failed Flow requires explicit recovery")

                pending_question = uow.questions.pending_for_flow(flow_id)
                if (
                    expected_question_id is not None
                    and (
                        pending_question is None
                        or pending_question.id != expected_question_id
                    )
                ):
                    raise FlowServiceError("question is not the pending Flow question")
                flow_input = FlowInput(
                    id=input_id,
                    flow_id=flow.id,
                    input_type=(
                        InputType.QUESTION_ANSWER
                        if pending_question is not None
                        else InputType.TASK_REQUEST
                    ),
                    raw_text=raw_text,
                    status=InputStatus.RECEIVED,
                    idempotency_key=idempotency_key,
                    question_id=(
                        pending_question.id if pending_question is not None else None
                    ),
                )
                uow.inputs.add(flow_input)
                events = [
                    NewFlowEvent(
                        flow_id=flow.id,
                        input_id=flow_input.id,
                        event_type="input.received",
                        payload={"input_type": flow_input.input_type.value},
                    )
                ]
                must_queue = pending_question is None and (
                    flow.status
                    in {FlowStatus.RUNNING, FlowStatus.WAITING_APPROVAL}
                    or uow.tasks.active_for_flow(flow.id) is not None
                )
                if must_queue:
                    flow_input = replace(
                        flow_input,
                        status=InputStatus.QUEUED,
                        queue_sequence=uow.inputs.next_queue_sequence(flow.id),
                    )
                    uow.inputs.save(flow_input)
                    events.append(
                        NewFlowEvent(
                            flow_id=flow.id,
                            input_id=flow_input.id,
                            event_type="input.queued",
                            payload={"queue_sequence": flow_input.queue_sequence},
                        )
                    )
                flow = self._record_events(uow, flow, events)
            self._publish(uow)

            if must_queue:
                return FlowSubmission(
                    flow_id=flow.id,
                    status=flow.status.value,
                    accepted_input_id=flow_input.id,
                    last_committed_event_sequence=flow.last_event_sequence,
                )
            return self._analyze_and_finalize(
                flow_id=flow.id,
                input_id=flow_input.id,
                task_id=task_id,
                thread_id=thread_id,
                pending_question_id=(
                    pending_question.id if pending_question is not None else None
                ),
            )

    def _analyze_and_finalize(
        self,
        *,
        flow_id: str,
        input_id: str,
        task_id: str,
        thread_id: str,
        pending_question_id: str | None,
    ) -> FlowSubmission:
        with self.store.unit_of_work() as uow:
            flow = uow.flows.require(flow_id)
            flow_input = uow.inputs.require(input_id)
            memory = uow.memory.latest_for_flow(flow_id)
        memory_context = self.memory_importer.import_context(
            memory,
            authorized_scope=flow.authorized_scope,
        )
        analysis = self.input_adapter.analyze(
            flow_input.raw_text,
            flow_id=flow.id,
            input_id=flow_input.id,
            task_id=task_id,
            thread_id=thread_id,
            current_scope=flow.authorized_scope,
            memory_context=memory_context,
            memory_version=flow.memory_version,
            model_provider=flow.default_provider,
        )

        with self.store.unit_of_work() as uow:
            flow = uow.flows.require(flow_id)
            flow_input = uow.inputs.require(input_id)
            pending_question = (
                uow.questions.require(pending_question_id)
                if pending_question_id is not None
                else None
            )
            normalized = (
                analysis.normalized_intent.to_dict()
                if analysis.normalized_intent is not None
                else None
            )
            if analysis.error_code:
                failed_input = replace(
                    flow_input,
                    status=InputStatus.FAILED,
                    normalized_intent=normalized,
                    error_code=analysis.error_code,
                    processed_at=utc_now(),
                )
                uow.inputs.save(failed_input)
                flow = self._record_events(
                    uow,
                    flow,
                    (
                        NewFlowEvent(
                            flow_id=flow.id,
                            input_id=flow_input.id,
                            event_type="input.rejected",
                            severity="warning",
                            payload={"error_code": analysis.error_code},
                        ),
                    ),
                )
                result = self._submission(uow, flow, failed_input)
                handoff_request = None
            elif analysis.task_request is not None:
                result, flow, handoff_request = self._create_task(
                    uow,
                    flow,
                    flow_input,
                    analysis,
                    pending_question,
                )
            elif analysis.pending_question is not None:
                result, flow = self._create_question(
                    uow,
                    flow,
                    flow_input,
                    analysis,
                    pending_question,
                )
                handoff_request = None
            else:
                rejected = replace(
                    flow_input,
                    status=InputStatus.REJECTED,
                    normalized_intent=normalized,
                    error_code="intent_not_executable",
                    processed_at=utc_now(),
                )
                uow.inputs.save(rejected)
                flow = self._record_events(
                    uow,
                    flow,
                    (
                        NewFlowEvent(
                            flow_id=flow.id,
                            input_id=flow_input.id,
                            event_type="input.rejected",
                            payload={"error_code": rejected.error_code},
                        ),
                    ),
                )
                result = self._submission(uow, flow, rejected)
                handoff_request = None
        self._publish(uow)
        if handoff_request is not None:
            self.task_handoff.start_task(handoff_request)
        return replace(
            result,
            last_committed_event_sequence=flow.last_event_sequence,
        )

    def _create_task(
        self,
        uow: UnitOfWork,
        flow: Flow,
        flow_input: FlowInput,
        analysis: FlowInputAnalysis,
        pending_question: PendingQuestion | None,
    ) -> tuple[FlowSubmission, Flow, Any]:
        request = analysis.task_request
        assert request is not None
        if uow.tasks.active_for_flow(flow.id) is not None:
            queued = replace(
                flow_input,
                status=InputStatus.QUEUED,
                normalized_intent=analysis.normalized_intent.to_dict()
                if analysis.normalized_intent is not None
                else None,
                queue_sequence=uow.inputs.next_queue_sequence(flow.id),
            )
            uow.inputs.save(queued)
            flow = self._record_events(
                uow,
                flow,
                (
                    NewFlowEvent(
                        flow_id=flow.id,
                        input_id=flow_input.id,
                        event_type="input.queued",
                        payload={"queue_sequence": queued.queue_sequence},
                    ),
                ),
            )
            return self._submission(uow, flow, queued), flow, None

        now = utc_now()
        normalized = analysis.normalized_intent
        accepted = replace(
            flow_input,
            task_id=request.task_id,
            normalized_intent=normalized.to_dict() if normalized is not None else None,
            status=InputStatus.ACCEPTED,
            processed_at=now,
        )
        uow.inputs.save(accepted)
        task = Task(
            id=request.task_id,
            flow_id=flow.id,
            origin_input_id=flow_input.id,
            title=normalized.title if normalized is not None else flow.title,
            goal=request.goal,
            thread_id=request.thread_id,
            status=TaskStatus.QUEUED,
            memory_version_read=request.memory_version,
            request_snapshot=public_serialize(request),
        )
        uow.tasks.add(task)
        events: list[NewFlowEvent] = [
            NewFlowEvent(
                flow_id=flow.id,
                task_id=task.id,
                input_id=flow_input.id,
                event_type="input.analyzed",
                payload={
                    "intent": request.intent,
                    "authorized_scope": list(request.authorized_scope),
                },
            )
        ]
        if pending_question is not None:
            answered = replace(
                pending_question,
                status=QuestionStatus.ANSWERED,
                answer_input_id=flow_input.id,
                answered_at=now,
            )
            uow.questions.save(answered)
            events.append(
                NewFlowEvent(
                    flow_id=flow.id,
                    task_id=task.id,
                    input_id=flow_input.id,
                    event_type="question.answered",
                    payload={"question_id": answered.id},
                )
            )
        events.extend(
            (
                NewFlowEvent(
                    flow_id=flow.id,
                    task_id=task.id,
                    input_id=flow_input.id,
                    event_type="task.created",
                    payload={
                        "thread_id": task.thread_id,
                        "memory_version": task.memory_version_read,
                    },
                ),
                NewFlowEvent(
                    flow_id=flow.id,
                    task_id=task.id,
                    input_id=flow_input.id,
                    event_type="input.accepted",
                    payload={"task_id": task.id},
                ),
                NewFlowEvent(
                    flow_id=flow.id,
                    task_id=task.id,
                    event_type="flow.status_changed",
                    payload={
                        "from": flow.status.value,
                        "to": FlowStatus.RUNNING.value,
                    },
                ),
            )
        )
        running = replace(
            flow,
            title=normalized.title if normalized is not None else flow.title,
            language=normalized.language if normalized is not None else flow.language,
            status=FlowStatus.RUNNING,
            active_task_id=task.id,
            authorized_scope=request.authorized_scope,
            updated_at=now,
            finished_at=None,
        )
        running = self._record_events(uow, running, events)
        return (
            FlowSubmission(
                flow_id=flow.id,
                task_id=task.id,
                status=running.status.value,
                accepted_input_id=accepted.id,
                last_committed_event_sequence=running.last_event_sequence,
            ),
            running,
            request,
        )

    def _create_question(
        self,
        uow: UnitOfWork,
        flow: Flow,
        flow_input: FlowInput,
        analysis: FlowInputAnalysis,
        pending_question: PendingQuestion | None,
    ) -> tuple[FlowSubmission, Flow]:
        now = utc_now()
        normalized = analysis.normalized_intent
        if pending_question is not None:
            unresolved = replace(
                flow_input,
                status=InputStatus.REJECTED,
                normalized_intent=normalized.to_dict() if normalized else None,
                error_code="question_unresolved",
                processed_at=now,
            )
            uow.inputs.save(unresolved)
            flow = self._record_events(
                uow,
                flow,
                (
                    NewFlowEvent(
                        flow_id=flow.id,
                        input_id=flow_input.id,
                        event_type="input.rejected",
                        payload={
                            "error_code": unresolved.error_code,
                            "question_id": pending_question.id,
                        },
                    ),
                ),
            )
            return self._submission(uow, flow, unresolved), flow

        question = analysis.pending_question
        assert question is not None
        if analysis.proposed_scope:
            question = replace(
                question,
                expected_answer_schema={
                    **question.expected_answer_schema,
                    "proposed_roots": list(analysis.proposed_scope),
                },
            )
        accepted = replace(
            flow_input,
            question_id=question.id,
            normalized_intent=normalized.to_dict() if normalized else None,
            status=InputStatus.ACCEPTED,
            processed_at=now,
        )
        uow.inputs.save(accepted)
        uow.questions.add(question)
        waiting = replace(
            flow,
            title=normalized.title if normalized is not None else flow.title,
            language=normalized.language if normalized is not None else flow.language,
            status=FlowStatus.WAITING_USER,
            active_task_id=None,
            updated_at=now,
            finished_at=None,
        )
        waiting = self._record_events(
            uow,
            waiting,
            (
                NewFlowEvent(
                    flow_id=flow.id,
                    input_id=flow_input.id,
                    event_type="input.analyzed",
                    payload={
                        "scope_quality": normalized.scope_quality.value
                        if normalized is not None
                        else "unknown"
                    },
                ),
                NewFlowEvent(
                    flow_id=flow.id,
                    input_id=flow_input.id,
                    event_type="question.created",
                    payload={
                        "question_id": question.id,
                        "kind": question.kind.value,
                    },
                ),
                NewFlowEvent(
                    flow_id=flow.id,
                    input_id=flow_input.id,
                    event_type="input.accepted",
                    payload={"question_id": question.id},
                ),
                NewFlowEvent(
                    flow_id=flow.id,
                    event_type="flow.status_changed",
                    payload={
                        "from": flow.status.value,
                        "to": FlowStatus.WAITING_USER.value,
                    },
                ),
            ),
        )
        return (
            FlowSubmission(
                flow_id=flow.id,
                question_id=question.id,
                status=waiting.status.value,
                accepted_input_id=accepted.id,
                last_committed_event_sequence=waiting.last_event_sequence,
            ),
            waiting,
        )

    def _validate_approval(
        self,
        flow: Flow,
        task: Task,
        approval: ApprovalRequest,
        decisions: list[ApprovalDecision],
        *,
        truth_version: int,
    ) -> None:
        if approval.flow_id != flow.id or task.flow_id != flow.id:
            raise ApprovalResolutionError("approval does not belong to Flow")
        if approval.status is not ApprovalStatus.PENDING:
            raise ApprovalResolutionError("approval is not pending")
        if approval.truth_version != int(truth_version):
            raise ApprovalResolutionError("approval truth version is stale")
        if not decisions:
            raise ApprovalResolutionError("approval decisions are required")
        action_ids = [item.action_id for item in decisions]
        if len(action_ids) != len(set(action_ids)):
            raise ApprovalResolutionError("duplicate approval Action decision")
        if set(action_ids) != set(approval.action_ids):
            raise ApprovalResolutionError("approval Action decisions do not match request")
        if task.status is not TaskStatus.WAITING_APPROVAL:
            raise ApprovalResolutionError("approval Task is not waiting for approval")

    def _validate_checkpoint(
        self,
        approval: ApprovalRequest,
        task: Task,
        checkpoint: dict[str, Any],
    ) -> None:
        if str(checkpoint.get("flow_id") or "") != approval.flow_id:
            raise ApprovalResolutionError("approval Flow does not match checkpoint")
        if str(checkpoint.get("task_id") or "") != task.id:
            raise ApprovalResolutionError("approval Task does not match checkpoint")
        checkpoint_request = dict(checkpoint.get("approval_request") or {})
        if str(checkpoint_request.get("id") or "") != approval.id:
            raise ApprovalResolutionError("approval request does not match checkpoint")
        if int(checkpoint_request.get("truth_version", -1)) != approval.truth_version:
            raise ApprovalResolutionError("approval truth version does not match checkpoint")
        if set(checkpoint_request.get("action_ids") or ()) != set(approval.action_ids):
            raise ApprovalResolutionError("approval Actions do not match checkpoint")

    def _record_events(
        self,
        uow: UnitOfWork,
        flow: Flow,
        events: Iterable[NewFlowEvent],
    ) -> Flow:
        recorded = []
        for event in events:
            if self.event_sink is not None:
                recorded.append(self.event_sink.record(uow, event))
            else:
                recorded.append(uow.events.append(event))
        if recorded:
            flow = replace(flow, last_event_sequence=recorded[-1].sequence)
        uow.flows.save(flow)
        return flow

    def _publish(self, uow: UnitOfWork) -> None:
        if self.event_sink is not None:
            self.event_sink.publish_committed(uow)

    def _submission(
        self,
        uow: UnitOfWork,
        flow: Flow,
        flow_input: FlowInput,
    ) -> FlowSubmission:
        return FlowSubmission(
            flow_id=flow.id,
            task_id=flow_input.task_id,
            question_id=flow_input.question_id,
            status=flow.status.value,
            accepted_input_id=flow_input.id,
            last_committed_event_sequence=max(
                flow.last_event_sequence,
                uow.events.latest_sequence(flow.id),
            ),
        )

    def _flow_lock(self, flow_id: str) -> RLock:
        with self._locks_guard:
            return self._flow_locks.setdefault(flow_id, RLock())


def _task_runtime_state(task: Task) -> dict[str, Any]:
    for snapshot in (task.result_snapshot, task.request_snapshot):
        if not isinstance(snapshot, dict):
            continue
        nested = snapshot.get("runtime_state")
        if isinstance(nested, dict) and isinstance(nested.get("ptt_dag"), dict):
            return deepcopy(nested)
        if isinstance(snapshot.get("ptt_dag"), dict):
            return deepcopy(snapshot)
    return {}


def _required(value: str, name: str) -> str:
    result = str(value).strip()
    if not result:
        raise ValueError(f"{name} is required")
    return result


def _initial_title(raw_text: str) -> str:
    compact = " ".join(raw_text.split())
    return compact[:120]


def _stable_id(prefix: str, value: str) -> str:
    return f"{prefix}-{uuid5(NAMESPACE_URL, f'xuanjipt:{prefix}:{value}').hex}"


def _normalized_from_snapshot(
    raw_text: str,
    snapshot: dict[str, Any],
) -> NormalizedIntent:
    try:
        return NormalizedIntent(
            raw_text=raw_text,
            language=str(snapshot.get("language") or "und"),
            title=str(snapshot.get("title") or _initial_title(raw_text)),
            intent_class=str(snapshot.get("intent_class") or "penetration_test"),
            assessment_intent=(
                str(snapshot["assessment_intent"])
                if snapshot.get("assessment_intent") is not None
                else None
            ),
            goal=str(snapshot.get("goal") or raw_text),
            constraints=dict(snapshot.get("constraints") or {}),
            targets=tuple(snapshot.get("targets") or ()),
            scope_quality=ScopeQuality(
                snapshot.get("scope_quality") or ScopeQuality.EXPLICIT
            ),
            reason=str(snapshot.get("reason") or "scope amendment confirmed"),
        )
    except (TypeError, ValueError) as exc:
        raise ScopeAmendmentError(
            "origin request has an invalid normalized intent snapshot"
        ) from exc
