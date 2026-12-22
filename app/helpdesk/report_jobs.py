"""Relatórios de temas em segundo plano (Asynchronous Request-Reply), com estado em memória.

Ciclo de vida de cada tarefa: pending (aceita, lendo os tickets) -> running (lotes em
andamento) -> done (relatório pronto) ou failed (motivo). Os lotes de todas as tarefas
dividem um único pool com `max_parallel_batches` threads: é o teto de chamadas
simultâneas do relatório ao gateway, qualquer que seja o número de pedidos.

Estado só em memória: reiniciar a aplicação perde as tarefas (fora de escopo).
"""

import threading
import time
import uuid
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from dataclasses import dataclass, replace

from . import report
from .ports import LanguageModel, ModelUnavailableError, TicketSource
from .schemas import PeriodInput, TopicsReport

PENDING, RUNNING, DONE, FAILED = "pending", "running", "done", "failed"
# Folga do watchdog de leitura: se a thread da tarefa morrer sem concluir, quem
# consultar o status depois do prazo encontra a tarefa em failed.
WATCHDOG_GRACE_S = 5.0


@dataclass(frozen=True)
class TopicsReportJob:
    id: str
    period: PeriodInput
    deadline: float  # time.monotonic()
    state: str = PENDING
    done_batches: int = 0
    total_batches: int | None = None
    reason: str | None = None
    result: TopicsReport | None = None
    finished_at: float | None = None

    @property
    def progress(self) -> str:
        total = "?" if self.total_batches is None else self.total_batches
        return f"{self.done_batches}/{total}"


class TopicsReportJobs:
    def __init__(self, model: LanguageModel, source: TicketSource, tickets_per_call: int,
                 max_parallel_batches: int, deadline_s: float, retention_s: float):
        self._model = model
        self._source = source
        self._tickets_per_call = tickets_per_call
        self._deadline_s = deadline_s
        self._retention_s = retention_s
        self._batches = ThreadPoolExecutor(max_workers=max_parallel_batches, thread_name_prefix="topics-batch")
        self._jobs: dict[str, TopicsReportJob] = {}
        self._lock = threading.Lock()

    def submit(self, period: PeriodInput) -> TopicsReportJob:
        """Aceita o pedido e devolve na hora; tickets e lotes ficam para a thread da tarefa."""
        job = TopicsReportJob(id=uuid.uuid4().hex, period=period, deadline=time.monotonic() + self._deadline_s)
        with self._lock:
            self._forget_expired()
            self._jobs[job.id] = job
        threading.Thread(target=self._run, args=(job.id,), name=f"topics-job-{job.id[:8]}", daemon=True).start()
        return job

    def get(self, job_id: str) -> TopicsReportJob | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None and job.state in (PENDING, RUNNING) and time.monotonic() > job.deadline + WATCHDOG_GRACE_S:
                job = self._update(job_id, state=FAILED, reason="Prazo máximo do relatório excedido",
                                   finished_at=time.monotonic())
            return job

    def _run(self, job_id: str) -> None:
        try:
            self._produce(job_id)
        except Exception:  # a tarefa nunca fica presa em running por um erro inesperado
            self._finish(job_id, FAILED, reason="Erro interno ao gerar o relatório")

    def _produce(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs[job_id]
        total_tickets, contents = report.split(job.period, self._source, self._tickets_per_call)
        with self._lock:
            job = self._update(job_id, state=RUNNING, total_batches=len(contents))

        cancelled = threading.Event()
        futures = [self._batches.submit(self._summarize, job_id, content, cancelled) for content in contents]
        _, pending = wait(futures, timeout=max(0.0, job.deadline - time.monotonic()), return_when=FIRST_EXCEPTION)

        failed = next(((index, f.exception()) for index, f in enumerate(futures)
                       if f.done() and not f.cancelled() and f.exception() is not None), None)
        if failed is not None or pending:
            # Primeira falha definitiva (o gateway já esgotou primário, fallback e fraco)
            # ou prazo esgotado: os lotes que ainda não começaram não começam mais.
            cancelled.set()
            for future in futures:
                future.cancel()
            self._finish(job_id, FAILED, reason=_reason(failed, len(futures)))
            return

        answers = [future.result() for future in futures]  # ordem dos lotes, não de término
        self._finish(job_id, DONE, result=report.merge(job.period, total_tickets, answers))

    def _summarize(self, job_id: str, content: str, cancelled: threading.Event) -> list[dict] | None:
        if cancelled.is_set():
            return None
        answer = report.summarize(content, self._model)
        with self._lock:
            self._update(job_id, done_batches=self._jobs[job_id].done_batches + 1)
        return answer

    def _finish(self, job_id: str, state: str, **changes) -> None:
        with self._lock:
            if self._jobs[job_id].state in (PENDING, RUNNING):  # o watchdog de leitura pode ter chegado antes
                self._update(job_id, state=state, finished_at=time.monotonic(), **changes)

    def _update(self, job_id: str, **changes) -> TopicsReportJob:
        job = replace(self._jobs[job_id], **changes)
        self._jobs[job_id] = job
        return job

    def _forget_expired(self) -> None:
        now = time.monotonic()
        expired = [job_id for job_id, job in self._jobs.items()
                   if job.finished_at is not None and now - job.finished_at > self._retention_s]
        for job_id in expired:
            del self._jobs[job_id]


def _reason(failed: tuple[int, BaseException] | None, total: int) -> str:
    if failed is None:
        return "Prazo máximo do relatório excedido"
    index, error = failed
    detail = error.detail if isinstance(error, ModelUnavailableError) else "Erro ao processar o lote"
    return f"{detail} (lote {index + 1} de {total})"
