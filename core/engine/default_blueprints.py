# core/engine/default_blueprints.py
from core.engine.action_model import AIActionBlueprint, ActionStep

class DefaultBlueprints:
    @staticmethod
    def get_citation_coverage_steps(answer_key="final_answer", context_key="rag_context", ui_target="chat_dock") -> list[ActionStep]:
        """Validate answer-to-evidence coverage without another model call."""
        return [ActionStep(
            step_id="validate_citation_coverage",
            step_type="CITATION_VALIDATE",
            inputs={"answer": f"{{{answer_key}}}", "context": f"{{{context_key}}}"},
            output_key="citations",
            ui_format="chat_widgets",
            ui_target=ui_target,
            status_text="Validating source support…",
        )]

    @staticmethod
    def get_universal_citation_step(answer_key="final_answer", context_key="rag_context", ui_target="floating") -> ActionStep:
        # System prompt lives in PromptManager ("Widget - Citation Step") so it is user-editable.
        # Query is compact: just the content blocks, no repeated instruction text.
        query_text = f"SOURCE:\n{{{context_key}}}\n\nANSWER:\n{{{answer_key}}}"
        return ActionStep(
            step_id="generate_citation_coverage",
            step_type="LLM_QUERY",
            inputs={"query": query_text},
            system_prompt="{prompt:Widget - Citation Step}",
            output_schema={
                "citations": [{
                    "doc_name": "filename.pdf",
                    "quote": "exact verbatim sentence from source",
                    "note": "specific answer claim this quote proves",
                    "source": "label of the passage, e.g. S3",
                }]
            },
            llm_options={"temperature": 0.05, "num_predict": 4096, "num_ctx": 32768},
            output_key="citations",
            citation_source_key=context_key,
            ui_format="chat_widgets",
            ui_target=ui_target,
            status_text="Generating source citations...",
            required_context=[],
        )

    @staticmethod
    def get_manifest_update_steps(user_key="user_query", answer_key="final_answer", ui_target="chat_dock") -> list[ActionStep]:
        """A short request with the project's own notes and sources, then one small model call."""
        from core.engine.steps.board_proposal_steps import ANSWER_CONTEXT, MANIFEST_TOKENS
        return [
            ActionStep(
                step_id="prepare_manifest_update", step_type="MANIFEST_REQUEST",
                inputs={"question": f"{{{user_key}}}", "answer": f"{{{answer_key}}}"},
                output_key="manifest_request", ui_format="silent", ui_target=ui_target,
            ),
            ActionStep(
                step_id="update_project_manifest", step_type="LLM_QUERY",
                inputs={"query_state_key": "manifest_request", "prose_budget": True},
                prompt_key="Manifest Changes System", required_prompt_keys=["Manifest Changes Query"],
                # The answer model, at the answer's context size: already loaded, and able to follow the task.
                model_role="main_answer_model", allow_manifest_updates=True, manifest_update_protocol="lines",
                llm_retry_attempts=1, output_key="manifest_update_result", ui_format="silent", ui_target=ui_target,
                llm_options={"temperature": 0.1, "num_predict": MANIFEST_TOKENS, "num_ctx": ANSWER_CONTEXT, "think": False},
            ),
        ]

    @staticmethod
    def get_project_manifest_update_blueprint(
        pm=None, ui_target: str = "chat_dock",
    ) -> AIActionBlueprint:
        """Small registered workflow used after an answer has completed.

        Keeping the manifest mutation in its own master-runner job prevents an
        optional second model call (and its retry) from delaying the answer.
        """
        return AIActionBlueprint(
            name="Project Manifest Update",
            description="Review a completed answer for durable project changes.",
            steps=DefaultBlueprints.get_manifest_update_steps(
                user_key="manifest_user_query",
                answer_key="manifest_answer",
                ui_target=ui_target,
            ),
        )

    @staticmethod
    def get_manifest_update_dispatch_step(
        user_key="user_query",
        answer_key="final_answer",
        ui_target="chat_dock",
    ) -> ActionStep:
        """Queue the registered manifest workflow without blocking this run."""
        return ActionStep(
            step_id="queue_project_manifest_update",
            step_type="DISPATCH_EVENT",
            inputs={
                "signal_name": "workflow_action_requested",
                "intent": "RUN_BLUEPRINT",
                "payload": {
                    "blueprint_id": "project_manifest_update",
                    "target_id": ui_target,
                    "job_name": "Project Manifest Update",
                    "job_type": "Background Intelligence",
                    "initial_state": {
                        "manifest_user_query": f"{{{user_key}}}",
                        "manifest_answer": f"{{{answer_key}}}",
                        "include_manifest": True,
                        "allow_manifest_updates": True,
                    },
                },
            },
            output_key="manifest_update_job",
            ui_format="silent",
            ui_target=ui_target,
            status_text="Queueing project manifest review…",
        )

    @staticmethod
    def get_auto_build_graph_step(source_key="final_answer") -> ActionStep:
        query_text = (
            "{prompt:Auto Build Graph Query}\n\n"
            "--- AI RESPONSE TO MAP ---\n"
            f"{{{source_key}}}"
        )
        
        graph_schema = {
            "nodes": [{
                "id": "n1",
                "quote": "OPTIONAL: Exact verbatim quote",
                "note": "Core concept",
                "doc_name": "OPTIONAL",
                "color": "#4a148c"
            }],
            "edges": [{"source": "n1", "target": "n2", "label": "relationship"}]
        }
        return ActionStep(
            step_id="auto_build_graph",
            step_type="LLM_QUERY",
            inputs={"query": query_text},
            system_prompt="{prompt:Auto Build Graph System}",
            output_schema=graph_schema,
            output_key="ai_graph",
            ui_format="workspace_graph", 
            ui_target="floating",
            llm_options={"temperature": 0.1, "json_mode": True, "num_predict": 6000, "num_ctx": 32768},
            required_context=["workspace"] 
        )

    @staticmethod
    def get_board_change_steps(source_key="final_answer", question_key="user_query", ui_target="chat_dock") -> list[ActionStep]:
        """Suggest planned cards, quotes, edits and links from an answer. The user reviews them before import."""
        from core.engine.steps.board_proposal_steps import ANSWER_CONTEXT, BOARD_TOKENS
        return [
            ActionStep(
                step_id="prepare_board_changes", step_type="BOARD_CHANGES_REQUEST",
                inputs={"question": f"{{{question_key}}}", "answer_state_key": source_key},
                output_key="board_changes_request", ui_format="progress", ui_target=ui_target,
                status_text="Preparing suggestions for your board",
            ),
            ActionStep(
                step_id="write_board_changes", step_type="LLM_QUERY",
                inputs={"query_state_key": "board_changes_request", "prose_budget": True},
                prompt_key="Board Changes System", system_prompt="{board_changes_rule}",
                required_prompt_keys=["Board Changes Edit Rule", "Board Changes Query"],
                model_role="main_answer_model", output_key="board_changes_written", ui_format="progress",
                ui_target=ui_target, status_text="Planning cards and links for your board",
                llm_options={"temperature": 0.2, "num_predict": BOARD_TOKENS, "num_ctx": ANSWER_CONTEXT, "think": False},
            ),
            ActionStep(
                step_id="check_board_changes", step_type="BOARD_CHANGES_CHECK",
                inputs={"written_state_key": "board_changes_written"}, output_key="board_changes_summary",
                ui_format="progress", ui_target=ui_target, conversation_role="assistant",
                status_text="Checking the suggested cards and quotes",
            ),
        ]

    # -- Workspace tools (generative; results are reviewed in the workspace before anything changes) --
    WEAKPOINT_SCHEMA = {"weakpoints": [{"cards": ["n1"], "problem": "single_source",
                                        "why": "one sentence", "next_step": "one sentence"}]}
    GROUP_SCHEMA = {"groups": [{"label": "short theme", "cards": ["n1", "n2"], "reason": "one sentence"}]}

    @staticmethod
    def _workspace_step(step_id, system_key, query_key, output_key, *, schema=None, temperature=0.2,
                        max_tokens=900):
        return ActionStep(
            step_id=step_id, step_type="LLM_QUERY", system_prompt=f"{{prompt:{system_key}}}",
            inputs={"query": f"{{prompt:{query_key}}}"}, model_role="main_answer_model",
            llm_options={"json_mode": schema is not None, "temperature": temperature, "num_predict": max_tokens},
            output_schema=schema, output_mode="dialog", output_key=output_key,
            status_text="The local model is reading your cards…",
        )

    @staticmethod
    def get_workspace_group_blueprint(pm=None) -> AIActionBlueprint:
        return AIActionBlueprint(name="Group Selected Nodes", description="Suggest themes that group selected cards", steps=[
            DefaultBlueprints._workspace_step("suggest_groups", "AI Group Worker", "Workspace Group Query",
                                              "group_suggestions", schema=DefaultBlueprints.GROUP_SCHEMA)
        ])

    @staticmethod
    def get_workspace_outline_blueprint(pm=None) -> AIActionBlueprint:
        return AIActionBlueprint(name="Generate Workspace Outline", description="Draft an outline from workspace cards", steps=[
            DefaultBlueprints._workspace_step("generate_outline", "Workspace Outline System", "Workspace Outline Query",
                                              "outline_text", temperature=0.3, max_tokens=1200)
        ])

    @staticmethod
    def get_workspace_weakpoints_blueprint(pm=None) -> AIActionBlueprint:
        return AIActionBlueprint(name="Identify Workspace Weakpoints", description="List specific weak spots in an argument", steps=[
            DefaultBlueprints._workspace_step("identify_weakpoints", "Workspace Weakpoints System",
                                              "Workspace Weakpoints Query", "weakpoints",
                                              schema=DefaultBlueprints.WEAKPOINT_SCHEMA, temperature=0.1)
        ])

    @staticmethod
    def get_universal_chat_blueprint(pm, model: str = "{selected_model}") -> AIActionBlueprint:
        advanced_steps = [
            ActionStep(
                step_id="initial_deep_rag",
                step_type="RAG_SEARCH",
                inputs={
                    "queries": ["{user_query}"],
                    "allowed_docs": "{active_rag_docs}",
                    "tag_filters": "{active_rag_tags}",
                    "tag_logic": "{active_rag_tag_logic}",
                    "n_results": 8,
                },
                output_key="initial_rag_context",
                ui_format="status",
                ui_target="chat_dock",
                status_text="Running an initial document search...",
            ),
            ActionStep(
                step_id="collect_source_statistics",
                step_type="SOURCE_STATISTICS",
                inputs={
                    "allowed_docs": "{active_rag_docs}",
                    "metrics": ["page_count", "indexed_chunk_count", "file_size_bytes"],
                },
                output_key="source_statistics",
                ui_format="status",
                ui_target="chat_dock",
                status_text="Measuring source coverage and document size...",
            ),
            ActionStep(
                step_id="plan_adaptive_research",
                step_type="LLM_QUERY",
                inputs={
                    "query": (
                        "{prompt:Plan Adaptive Research Query}\n\n"
                        "USER REQUEST:\n{user_query}\n\n"
                        "SOURCE STATISTICS:\n{source_statistics}\n\n"
                        "INITIAL SEARCH CONTEXT:\n{initial_rag_context}"
                    )
                },
                prompt_key="General Assistant",
                model_role="fast_worker_model",
                output_schema={
                    "searches": [{
                        "topic": "Distinct open topic to understand",
                        "query": "Targeted semantic search query",
                        "reason": "Why this search is needed for a complete answer",
                    }]
                },
                llm_options={"temperature": 0.2, "num_predict": 1800, "num_ctx": 32768},
                output_key="research_plan",
                ui_format="status",
                ui_target="chat_dock",
                status_text="Identifying open topics for deeper research...",
            ),
            ActionStep(
                step_id="run_targeted_research",
                step_type="RAG_SEARCH",
                inputs={
                    "queries": "{research_plan}",
                    "allowed_docs": "{active_rag_docs}",
                    "tag_filters": "{active_rag_tags}",
                    "tag_logic": "{active_rag_tag_logic}",
                    "n_results": 10,
                },
                output_key="targeted_contexts",
                ui_format="status",
                ui_target="chat_dock",
                status_text="Running the targeted research plan...",
            ),
            ActionStep(
                step_id="combine_research_context",
                step_type="PYTHON_SCRIPT",
                inputs={"script": (
                    "initial = str(state.get('initial_rag_context', '') or '')\n"
                    "targeted = str(state.get('targeted_contexts', '') or '')\n"
                    "pieces = [initial, targeted]\n"
                    "result = '\\n\\n'.join(piece for piece in pieces if piece.strip())"
                )},
                output_key="rag_context",
                ui_format="status",
                ui_target="chat_dock",
                status_text="Combining evidence from all searches...",
            ),
        ]

        standard_steps = [
            ActionStep(
                step_id="fast_rag",
                step_type="RAG_SEARCH",
                inputs={
                    "queries": ["{user_query}"],
                    "allowed_docs": "{active_rag_docs}",
                    "tag_filters": "{active_rag_tags}",
                    "tag_logic": "{active_rag_tag_logic}",
                    "n_results": 12,
                },
                output_key="rag_context",
                ui_format="silent",
            ),
        ]

        return AIActionBlueprint(
            name="Chat - Universal Agent", 
            description="Dynamically scales its research depth based on your settings.",
            expected_inputs=[
                {"key": "use_advanced_rag", "type": "boolean", "label": "Enable Deep Research", "default": False}
            ],
            steps=[
                ActionStep(
                    step_id="rag_router", 
                    step_type="BRANCH", 
                    inputs={"logic": "state.get('use_advanced_rag', False) == True"},
                    if_true=advanced_steps,
                    if_false=standard_steps
                ),
                ActionStep(
                    step_id="chat_response",
                    step_type="LLM_QUERY",
                    # {chat_history} expands to "" or "CONVERSATION HISTORY:\n...\n\n" via the tab's context contributor
                    inputs={"query": "{chat_history}--- DOCUMENT CONTEXT ---\n{rag_context}\n\nUser: {user_query}"},
                    model=model,
                    model_role="main_answer_model",
                    prompt_key="{chat_persona}",
                    required_context=["manifest", "selected_nodes"],
                    ui_format="live_stream",
                    ui_target="chat_dock",
                    output_key="final_answer",
                    inline_citations=False,
                    conversation_role="assistant",
                    show_reasoning=False,
                    llm_options={"temperature": 0.6, "num_predict": 7000, "num_ctx": 32768},
                ),
                *DefaultBlueprints.get_citation_coverage_steps(
                    answer_key="final_answer", context_key="rag_context", ui_target="chat_dock"
                ),
                ActionStep(
                    step_id="manifest_update_router",
                    step_type="BRANCH",
                    inputs={"logic": "state.get('allow_manifest_updates', False) == True"},
                    if_true=[DefaultBlueprints.get_manifest_update_dispatch_step(
                        user_key="user_query", answer_key="final_answer", ui_target="chat_dock"
                    )],
                    if_false=[],
                ),
                ActionStep(
                    step_id="graph_router",
                    step_type="BRANCH",
                    inputs={"logic": "state.get('output_workspace', False) == True"},
                    if_true=DefaultBlueprints.get_board_change_steps("final_answer"),
                    if_false=[]
                )
            ]
        )

    # ── Intelligence analysis modes (artifact-aware, retrieve→synthesize) ──


    @staticmethod
    def get_brainstorm_blueprint(pm, prompt_key: str, model: str = "{selected_model}", output_workspace: bool = False) -> AIActionBlueprint:
        steps = []
        if "RAG" in prompt_key:
            steps.append(ActionStep(
                step_id="gather_context", step_type="RAG_SEARCH",
                inputs={"queries": ["{query}"], "allowed_docs": "{active_rag_docs}", "tag_filters": "{active_rag_tags}", "tag_logic": "{active_rag_tag_logic}", "n_results": 12},
                output_key="context",
                ui_format="silent", ui_target="brainstorm_dock"
            ))
            
        # {chat_history} expands to "" or "CONVERSATION HISTORY:\n...\n\n" via context contributor
        query_text = "{chat_history}{prompt:Brainstorm Query}"
        if "RAG" in prompt_key:
            query_text += "\n\nDOCUMENT CONTEXT:\n{context}"

        required_context = ["manifest", "selected_nodes"]
        if "Workspace" in prompt_key:
            required_context.append("workspace")
        if "Analysis" in prompt_key:
            required_context.append("analyses")

        has_rag = "RAG" in prompt_key
        steps.append(
            ActionStep(
                step_id="brainstorm_reply", step_type="LLM_QUERY",
                inputs={"query": query_text},
                model=model, prompt_key=prompt_key,
                model_role="main_answer_model",
                required_context=required_context,
                ui_format="live_stream", ui_target="brainstorm_dock", output_key="final_answer",
                inline_citations=False,
                conversation_role="assistant",
                show_reasoning=False,
                llm_options={"temperature": 0.75, "num_predict": 7000, "num_ctx": 32768},
            )
        )
        if has_rag:
            steps.extend(DefaultBlueprints.get_citation_coverage_steps(
                answer_key="final_answer",
                context_key="context",
                ui_target="brainstorm_dock",
            ))
        steps.append(ActionStep(
            step_id="manifest_update_router",
            step_type="BRANCH",
            inputs={"logic": "state.get('allow_manifest_updates', False) == True"},
            if_true=[DefaultBlueprints.get_manifest_update_dispatch_step(
                user_key="query", answer_key="final_answer", ui_target="brainstorm_dock"
            )],
            if_false=[],
        ))
        steps.append(ActionStep(
            step_id="graph_router",
            step_type="BRANCH",
            inputs={"logic": "state.get('output_workspace', False) == True"},
            if_true=DefaultBlueprints.get_board_change_steps("final_answer", "query", "brainstorm_dock"),
            if_false=[],
        ))
            
        return AIActionBlueprint(name="Brainstorming", description="Strategy agent", steps=steps)

    @staticmethod
    def get_search_terms_blueprint(pm, model: str = "{selected_model}") -> AIActionBlueprint:
        return AIActionBlueprint(
            name="Generate Search Terms",
            description="AI generates a requested number of boolean academic search queries with angles.",
            steps=[
                ActionStep(
                    step_id="generate_queries",
                    step_type="LLM_QUERY",
                    inputs={"query": "{prompt:Search Terms Query}"},
                    model=model,
                    prompt_key="Search Term Generator",
                    model_role="fast_worker_model",
                    output_schema={
                        "search_terms": [
                            {
                                "term": "boolean search string",
                                "angle": "Short label, e.g. Main focus or Opposing view",
                                "reason": "One sentence explaining why this query helps",
                            }
                        ]
                    },
                    ui_format="search_terms",
                    ui_target="search_tab",
                    output_key="search_array",
                    required_context=["manifest"],
                )
            ],
        )


        


    @staticmethod
    def get_inline_foreach_blueprint(inline_type: str, inputs: dict, llm_options: dict, ui_format: str) -> AIActionBlueprint:
        if inline_type == "LLM_QUERY":
            return AIActionBlueprint(name="inline_llm", description="", steps=[
                ActionStep(
                    step_id="inline", step_type="LLM_QUERY", 
                    inputs={"query": inputs.get("inline_prompt", "{item}")}, 
                    system_prompt=inputs.get("inline_system", ""), 
                    llm_options=llm_options
                )
            ])
        elif inline_type == "RAG_SEARCH":
            return AIActionBlueprint(name="inline_rag", description="", steps=[
                ActionStep(
                    step_id="inline", step_type="RAG_SEARCH", 
                    inputs={"queries": [inputs.get("inline_query", "{item}")]}, 
                    ui_format=ui_format
                )
            ])
        return AIActionBlueprint(name="empty", description="", steps=[])


    @staticmethod
    def get_reword_blueprint(text_to_reword: str) -> AIActionBlueprint:
        return AIActionBlueprint(name="Reword Text", description="Rewrites text for clarity.", steps=[
            ActionStep(
                step_id="reword", step_type="LLM_QUERY",
                inputs={"query": f"\"{text_to_reword}\""},
                system_prompt="{prompt:Reword Text System}",
                ui_format="nested_outline", 
                ui_target="floating",
                ui_title="Reworded Text"
            )
        ])

    @staticmethod
    def get_similar_context_blueprint(text: str, allowed_docs: list) -> AIActionBlueprint:
        return AIActionBlueprint(name="Similar Context", description="Finds related chunks.", steps=[
            ActionStep(
                step_id="search", step_type="RAG_SEARCH",
                inputs={"queries": [text], "allowed_docs": allowed_docs, "n_results": 10}, # <--- ADDED N_RESULTS
                ui_format="results_dialog",
                ui_title="Similar Context Found",
                ui_target="floating"
            )
        ])

    @staticmethod
    def get_opposing_views_blueprint(text: str, allowed_docs: list) -> AIActionBlueprint:
        return AIActionBlueprint(name="Opposing Views", description="Finds counter-arguments.", steps=[
            ActionStep(
                step_id="fetch_context", step_type="RAG_SEARCH",
                inputs={"queries": [text], "allowed_docs": allowed_docs, "n_results": 30}, # <--- ADDED N_RESULTS
                output_key="rag_context", ui_format="silent"
            ),
            ActionStep(
                step_id="analyze_opposition", step_type="LLM_QUERY",
                inputs={"query": f"Original Text: '{text}'\n\nContext:\n{{rag_context}}"},
                system_prompt="{prompt:Opposing Views System}",
                output_schema=[{
                    "doc_name": "filename.pdf",
                    "page": 0,
                    "text": "exact verbatim opposing quote from the context"
                }],
                llm_options={"json_mode": True, "temperature": 0.3},
                ui_format="results_dialog",
                ui_title="Opposing Views Found",
                ui_target="floating"
            )
        ])
