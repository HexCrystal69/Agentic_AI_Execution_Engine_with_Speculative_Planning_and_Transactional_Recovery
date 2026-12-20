# Research Survey, System Comparison & Hypotheses

**Project:** Agentic AI Execution Engine with Speculative Planning and Transactional Recovery  
**Last Updated:** 2026-12-20 (Phase 1 Literature Review)  
**Status:** Verified primary bibliography compiled — **no novelty claims finalized until empirical benchmarking completes in Phase 6.**

---

## 1. Peer-Reviewed Foundations & Preprints

All identifiers below were verified via web lookup on 2026-12-20. Peer-reviewed publications, preprints, and engineering/standards documentation are explicitly separated.

### 1.1 Peer-Reviewed Distributed Systems & Security Papers

| # | Title | Authors (Year) | Venue | Verified Identifier | Methodology & Findings | Limitations / Relevance |
|---|---|---|---|---|---|---|
| P1 | **Sagas** | H. Garcia-Molina, K. Salem (1987) | ACM SIGMOD '87, pp. 249–259 | [DOI: 10.1145/38713.38742](https://doi.org/10.1145/38713.38742) | Decomposes long-lived transactions into sequences of sub-transactions `T_i` paired with compensating transactions `C_i` executed in reverse on abort. | Assumes semantic compensators exist; cannot undo truly irreversible external side effects. Directly grounds our `compensating`/`compensated` vs. `uncertain` lifecycle. |
| P2 | **On Optimistic Methods for Concurrency Control** | H. T. Kung, J. T. Robinson (1981) | ACM TODS, Vol. 6, No. 2, pp. 213–226 | [DOI: 10.1145/319566.319567](https://doi.org/10.1145/319566.319567) | Executes transactions without upfront locking (read phase), validates read/write conflicts at commit (validation phase), and aborts on conflict (write phase). | Abort/retry cost rises under high contention. Directly grounds our isolated speculative read-snapshot + OCC commit coordinator. |
| P3 | **Idempotence Is Not a Medical Condition** | P. Helland (2012) | ACM Queue 10(4), pp. 30–46 / CACM 55(5) | [DOI: 10.1145/2181796.2187821](https://doi.org/10.1145/2181796.2187821) | Explains why retries under unreliable networks produce duplicate delivery and why idempotency is mandatory for reliable distributed workflows. | Requires receiver cooperation; non-idempotent third-party APIs still exhibit ambiguous outcomes. Grounds our idempotency ledger and explicit non-claim of universal exactly-once. |
| P4 | **Ray: A Distributed Framework for Emerging AI Applications** | P. Moritz et al. (2018) | USENIX OSDI '18 | [USENIX Page](https://www.usenix.org/conference/osdi18/presentation/moritz) / [arXiv:1712.05889](https://arxiv.org/abs/1712.05889) | Dynamic task graphs + actors with an immutable distributed object store and lineage-based fault tolerance. | Targets general distributed AI compute; lacks built-in tool side-effect gating, Saga compensation, or LLM prompt-injection defenses. |
| P5 | **An LLM Compiler for Parallel Function Calling** | S. Kim, S. Moon, R. Tabrizi, N. Lee, M. W. Mahoney, K. Keutzer, A. Gholami (2024) | ICML 2024 | [arXiv:2312.04511](https://arxiv.org/abs/2312.04511) | Planner builds an explicit function-call DAG; Task Fetching Unit dispatches ready calls concurrently (reports up to 3.7× latency speedup and 6.7× cost reduction vs. sequential ReAct). | Addresses non-speculative parallel DAG execution of tool calls; does not provide durable checkpoints, lease fencing, OCC, Saga compensation, or side-effect gating. |
| P6 | **Not what you've signed up for: Compromising Real-World LLM-Integrated Applications with Indirect Prompt Injection** | K. Greshake, S. Abdelnabi, S. Mishra, C. Endres, T. Holz, M. Fritz (2023) | ACM AISec '23 | [arXiv:2302.12173](https://arxiv.org/abs/2302.12173) / `10.48550/arXiv.2302.12173` | Demonstrates that untrusted retrieved content (web pages, docs, tool responses) can hijack LLM control flow to exfiltrate data or invoke unauthorized tools. | Motivates treating all model/tool/retrieved text as untrusted data and enforcing RBAC/tool policy *outside* the LLM. |

### 1.2 Recent Preprints on Speculative Agent Execution (arXiv — Non-Peer-Reviewed Status Noted)

| # | Title | Authors / Date | Verified Identifier | Methodology & Relevance | Limitation / Gap vs. This Project |
|---|---|---|---|---|---|
| A1 | **Dynamic Speculative Agent Planning** | Y. Guan, Q. Lan, S. Fei, D. Ding, D. Acharya, C. Wang, W. Y. Wang, W. Hua (Sep 2025) | [arXiv:2509.01920](https://arxiv.org/abs/2509.01920) | Uses asynchronous online RL to steer the latency vs. token-cost trade-off for lossless speculative agent planning. | Focuses on planning acceleration; does not emphasize durable transactional recovery, OCC state isolation, or Saga compensation. |
| A2 | **Speculative Actions: A Lossless Framework for Faster Agentic Systems** | N. Ye, A. Ahuja, G. Liargkovas, Y. Lu, K. Kaffes, T. Peng (Oct 2025) | [arXiv:2510.04371](https://arxiv.org/abs/2510.04371) | Uses faster draft models to predict and speculatively execute likely next actions concurrently, committing only when verification matches. | Highlights action speculation; requires strict side-effect isolation and durable commit fencing for real-world transactional workflows. |
| A3 | **Act While Thinking: Accelerating LLM Agents via Pattern-Aware Speculative Tool Execution (PASTE)** | Y. Sui et al. (Mar 2026) | [arXiv:2603.18897](https://arxiv.org/abs/2603.18897) | Exploits recurring workflow interaction patterns to predict and speculatively execute tool calls while the LLM generates tokens. | Focuses on tool-latency overlap; relies on application flow regularity rather than multi-branch transactional recovery. |
| A4 | **Cost-Aware Speculative Execution for LLM-Agent Workflows: An Integrated Five-Dimension Method** | F. Fareed (Jun 2026) | [arXiv:2606.07846](https://arxiv.org/abs/2606.07846) | Formalizes economics, admissibility filters (side-effect-free/idempotent), and Bayesian posterior gating for costly speculative workflows. | Closely aligns with our budget-aware admissibility policy; our work integrates this directly with durable PostgreSQL checkpoints, lease fencing, OCC, Saga compensation, and zero-trust approvals. |
| A5 | **Speculate with Memory: Lossless Acceleration for LLM Agents** | Y. Li, Q. Ye, P. K. Choubey, J. Zhang, C.-S. Wu (Jul 2026) | [arXiv:2607.12236](https://arxiv.org/abs/2607.12236) | Equips stateless speculators with online contrastive transition tables, episodic memory, and confusion trackers to boost prediction accuracy. | Memory poisoning risk must be addressed when storing agent transition histories (mapped to our provenance & tenant-scoped memory design). |
| A6 | **AgentSpec: Speculative Decoding for Batch Inference of LLM Agents** | X. Wang, Z. Miao, Y. Zhu, H. Shen, Z. Wan, F. Yang, M. Zhang (Aug 2026, accepted at EMNLP) | [arXiv:2608.24004](https://arxiv.org/abs/2608.24004) | Serving-level speculative decoding using structure-isolated drafting and redundancy-aware budget allocation for agent batches. | **Important distinction:** token-level serving acceleration is complementary to—and distinct from—our workflow/branch-level speculative execution and recovery runtime. |

### 1.3 Technical Engineering Articles & Official System Documentation

| # | Resource | Author / Organization | Verified URL | Relevance |
|---|---|---|---|---|
| T1 | **How to do distributed locking** (2016) | M. Kleppmann | [martin.kleppmann.com](https://martin.kleppmann.com/2016/02/08/how-to-do-distributed-locking.html) | Demonstrates why TTL locks alone fail under GC/network pauses and why monotonically increasing **fencing tokens** checked at storage are required. Grounds `INV-04`. |
| T2 | **Temporal Durable Execution** | Temporal Technologies | [docs.temporal.io/durable-execution](https://docs.temporal.io/durable-execution) | Event-sourced deterministic replay, durable timers, activities, and worker reliability. |
| T3 | **LangGraph Persistence & Checkpointing** | LangChain | [Persistence Concepts](https://langchain-ai.github.io/langgraph/concepts/persistence/) | Superstep graph state checkpoints, human-in-the-loop interrupts, short-term memory. |
| T4 | **OWASP Top 10 for LLM Applications (2025)** | OWASP GenAI Security Project | [owasp.org LLM Top 10](https://owasp.org/www-project-top-10-for-large-language-model-applications/) | Canonical risk taxonomy (`LLM01` Prompt Injection, `LLM04` Poisoning, `LLM05` Improper Output Handling, `LLM06` Excessive Agency, `LLM10` Unbounded Consumption). |

*(Note: Apache Airflow and Prefect are batch/data-pipeline orchestrators planned for quick documentation verification if included in Phase 6 discussion; no unverified claims are made about them here.)*

---

## 2. Comparative Feature Matrix

| Capability | Temporal | LangGraph | Ray | LLMCompiler | This Engine (Target Design) |
|---|---|---|---|---|---|
| Core abstraction | Event-sourced workflow code | Stateful agent graph | Distributed tasks/actors | Function-call DAG | Typed DAG + speculation groups + versioned state tx |
| Parallel DAG scheduling | Async activity fan-out | Parallel superstep nodes | Dynamic task graph | Built-in dependency executor | Bounded topological waves + priority + VRAM slots |
| Speculative branch groups & winner commit | Manual code | Manual branching | Manual `ray.wait`/cancel | No (non-speculative) | First-class policy-gated speculation + atomic winner selection |
| Programmatic side-effect gating for speculation | Developer code | Developer code | No | No | Tool Gateway `SideEffectClass` gate (`INV-02`) |
| OCC read/write conflict detection | Single-history determinism | Reducer-based state | Immutable object refs | No | Versioned namespaces (`spec/<id>` vs. `committed`) + OCC |
| Saga compensation + `uncertain` reconciliation | Manual Saga pattern | Manual edges | No | No | First-class 11-state lifecycle (`compensating`/`compensated`/`uncertain`) |
| Lease + monotonic fencing token | Task queue matching/replay | Checkpointer thread lock | Owner-based lineage | No | PostgreSQL leases + monotonic `fencing_token` (`INV-04`) |
| Zero-trust Tool Gateway & bound approvals | External | External | External | External | Integrated policy + HMAC-bound single-use approval (`INV-08`) |

---

## 3. Candidate Research Gaps & Testable Hypotheses

Prior work demonstrates strong results in **individual silos**: parallel DAG planning (LLMCompiler), durable workflow replay (Temporal), speculative action/tool acceleration (DSP, Speculative Actions, PASTE, Cost-Aware Speculation), OCC (Kung & Robinson), Sagas (Garcia-Molina & Salem), fencing tokens (Kleppmann), and prompt-injection threat modeling (Greshake et al., OWASP).

**Candidate gap for this project to investigate:** Integrating *budget- and VRAM-aware speculative branch execution* together with *programmatic side-effect isolation*, *versioned OCC conflict detection*, *lease-fenced PostgreSQL durability*, *Saga compensation with explicit `uncertain` outcome reconciliation*, and *zero-trust bound human approvals* inside a single verifiable, local-first runtime—and empirically quantifying the latency, cost, wasted-compute, and recovery-time trade-offs under controlled fault and adversarial injection.

*(We explicitly avoid claiming first-ever novelty; Phase 6 benchmarks and ablations must determine whether and where the combined architecture outperforms baselines.)*

### Hypotheses (Tested in Phase 6)
- **H1 (Latency vs. Cost):** Budget-aware speculative branching reduces p50/p95 latency on ambiguous/high-variance read-only workloads vs. sequential and non-speculative parallel baselines, with bounded wasted token compute.
- **H2 (Safety):** Tool Gateway `SideEffectClass` gating + isolated `spec/<branch_id>` namespaces yield 0 unauthorized/discarded-branch external side effects across tested adversarial and failure cases.
- **H3 (Recovery):** Checkpoint-based selective recovery + lease fencing cuts recovery time and re-execution ratio vs. full restart while rejecting 100% of stale-worker commits.
- **H4 (Consistency):** OCC read-set checks prevent silent lost updates during concurrent branch commits.

## 4. Planned Ablations
- **A1:** Disable speculation (non-speculative parallel baseline).
- **A2:** Unbounded vs. budget/VRAM-aware speculation admission.
- **A3:** Disable checkpoint resume (full restart on crash).
- **A4:** Disable OCC conflict checks (isolated test harness only).
- **A5:** Disable Tool Gateway side-effect gating (isolated mock harness only).
