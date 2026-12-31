import json
import os

from core.registries import local_features
from core.utils.app_paths import shared_app_dir
from core.services.knowledge import board_prompts
from core.services.methodology import prompts as methodology_prompts

class PromptManager:
    CATEGORIES = {
        "Agent Personas": [
            "General Assistant", "RAG Agent Mode", "RAG Assistant Mode",
            "Evidence Extractor", "Search Term Generator",
            "Brainstorming Agent",
            "Auto Build Graph System", 
            "Ontology Claim Extraction Schema", "Ontology Evidence Extraction Schema",
            "AI Group Worker", "Workspace Outline System", "Workspace Weakpoints System",
            *board_prompts.SYSTEM_KEYS,
        ],
        "Tool & Feature Queries": [
            "Brainstorm Query", *methodology_prompts.QUERY_KEYS, *board_prompts.QUERY_KEYS, "Search Terms Query", "Advanced RAG Optimize Query",
            "Universal Citation Query",
            "Citation Coverage Query", "Manifest Update Query",
            "Manifest Structured Update Query",
            "Plan Adaptive Research Query",
            "Auto Build Graph Query",
            "Workspace Outline Query", "Workspace Weakpoints Query", "Workspace Group Query",
            "Async Teardown Buffer Query",
            "Generate Counter Argument Query",
        ],
        "Brainstorming Configurations": [
            "Brainstorm System - RAG Only", "Brainstorm System - RAG Enabled",
            "Brainstorm System - Default", *methodology_prompts.SYSTEM_KEYS
        ],
        "System & Engine Enforcers": [
            "Manifest Update Directive", "Manifest Structured Update Directive",
            "Manifest Structured JSON Enforcer",
            "JSON Schema Enforcer", "JSON Mode Enforcer",
            "Format Enforcer - Chat Widgets", "Format Enforcer - Data Table",
            "Format Enforcer - Card Grid", "Format Enforcer - Live Stream",
            "Inline Citation Directive", "Reasoning Disclosure Directive",
            "Context Budget Notice",
        ],
        "Widget Output Formats": [
            "Format Enforcer - Live Stream",
            "Format Enforcer - Chat Widgets",
            "Format Enforcer - Data Table",
            "Format Enforcer - Card Grid",
            "Format Enforcer - Nested Outline",
            "Format Enforcer - Search Terms",
            "Inline Citation Directive",
            "Widget - Citation Step",
        ],
        "Context Injectors": [
            "Context Inject - Manifest", "Context Inject - Workspace",
            "Context Inject - Selected"
        ],
        "Discovery & Extraction": [
            "Chart Analysis System v1",
            "Chart Evidence Policy v1",
            "Chart Structured Output v1",
            "Vision JSON Repair v1",
        ],
        "Intelligence": [
            "JSON Only Directive",
        ],
    }

    DEFAULT_PROMPTS = {
        "JSON Only Directive": (
            "Output only valid JSON matching the requested schema. Do not add markdown "
            "fences, commentary, or explanatory prose."
        ),
        # --- PERSONAS ---
        "General Assistant": "You are an intelligent AI assistant interacting with a user's workspace software. Follow their instructions exactly.",
        "Reasoning Disclosure Directive": "Before the final answer, include a concise reasoning section inside <think>...</think>. Then provide the final answer after the closing tag.",
        "Context Budget Notice": (
            "Context safety notice: Papyrus shortened the user/context payload "
            "to fit the selected model's {num_ctx}-token context budget. "
            "Prefer artifact retrieval or narrower source filters if important evidence is missing."
        ),
        "RAG Agent Mode": "You are an expert AI research agent.\nProvide comprehensive, highly detailed answers using ONLY the DOCUMENT CONTEXT provided in the user message.\nCRITICAL: Follow this exact structure to simulate your thought process. Do NOT deviate:\n\n<think>\n(Analyze the document context, plan your answer, and brainstorm VERBATIM quotes.)\n</think>",
        "RAG Assistant Mode": "You are an expert AI research assistant.\nProvide comprehensive answers using Markdown based ONLY on the DOCUMENT CONTEXT provided in the user message.",
        "Evidence Extractor": "You are an expert AI research assistant. Your task is to find concrete textual evidence to support the AI's final answer. Read the provided CONTEXT documents thoroughly. Extract highly relevant, VERBATIM quotes that strongly prove the claims made.",
        "Search Term Generator": (
            "You are an expert academic librarian. Generate EXACTLY {term_count} distinct "
            "(defaulting to 5 if no count is specified), high-value academic search queries using "
            "boolean operators (AND/OR) and exact phrases in quotes where useful. Respect any split "
            "requested in the user's goal (for example, 3 queries for the main focus and 2 targeting "
            "opposing views, critiques, or alternate perspectives). Label each query's angle briefly "
            "(e.g. 'Main focus', 'Opposing view', 'Context') and give a one-sentence reason "
            "explaining what it helps find or test."
        ),
        "Reword Text System": "You are an expert editor. Rewrite the following text to make it easier to understand and follow, while keeping all crucial information intact. Respond ONLY with the reworded text. Do not include introductory phrases.",
        "Opposing Views System": "Analyze the Context to find strong opposing views, counter-arguments, or contradictions to the Original Text. Extract the exact verbatim text that opposes it, along with its doc_name and page. ONLY output valid JSON.",
        "JSON Mode Instruction": "Respond with valid JSON only. No prose.",
        "Chart Analysis System v1": (
            "Read the attached chart and reconstruct its quantitative data. Preserve titles, category labels, axis titles, and series names exactly when legible. "
            "Omit unreadable points instead of inventing values."
        ),
        "Chart Evidence Policy v1": (
            "Mark a value exact only when an unqualified numeric data label is visibly printed beside that data point. "
            "Values inferred from axes, geometry, tick alignment, rounding, or approximate labels are estimated."
        ),
        "Chart Structured Output v1": (
            "Return the required structured chart result. Each point must have a numeric value and evidence_status exact or estimated. "
            "source_text is the visible printed label for exact values and a short basis for estimated values. "
            "Preserve the displayed numeric magnitude: for example, a printed 12.5% has numeric value 12.5."
        ),
        "Vision JSON Repair v1": (
            "Before responding, verify the result is valid JSON matching the supplied schema. Remove prose, markdown, unreadable points, and unsupported fields."
        ),
        "Brainstorming Agent": "You are a strategic research partner. Help the user brainstorm ideas, refine their thesis, and explore new angles.",
        "Auto Build Graph System": "You are a strict graph architect. Convert the provided text into a logical diagram. Output ONLY valid, fully closed JSON matching the exact schema. Do not truncate the JSON output.",
        "Ontology Claim Extraction Schema": "Extract claim nodes as JSON objects with type entity.claim and properties text, confidence, and claim_type. Claims must be concise assertions grounded in local project context.",
        "Ontology Evidence Extraction Schema": "Extract evidence nodes as JSON objects with type entity.evidence and properties exact_text, note_text, strength, status, source_id, and page_num. exact_text must be copied verbatim from local document context.",
        "AI Group Worker": "You help a researcher sort workspace cards into themes. Suggest groups; you never change the board. The board is JSON. Each card has an id (n1, n2, ...), its text, and may have: type (claim, question, quote, source, finding, ...), role (thesis, counterargument, warrant, limitation), counts (for, against, critiques, sources: evidence already linked to it), doc_name and page. Each edge has source, target and relation (supports, contradicts, critiques, answers, part_of, ...). Rules: suggest 2 to 5 groups; every group has at least 2 cards; a card may be in at most one group; leave out cards that fit no theme; labels are 2 to 6 words naming the shared idea (not 'Group 1', not a card's own text); the reason is one sentence saying what the cards have in common. Use only card ids that appear in the board. Output only JSON matching the schema.",

        # --- BRAINSTORMING CONFIGS ---
        "Brainstorm System - RAG Only": "You are a strict research strategist. You MUST base your ideas ONLY on the provided DOCUMENT CONTEXT. Do not hallucinate outside knowledge.",
        "Brainstorm System - RAG Enabled": "You are a creative brainstorming assistant. Synthesize the provided DOCUMENT CONTEXT with your general knowledge to generate expansive, helpful ideas.",
        "Brainstorm System - Default": "You are a highly creative brainstorming assistant. Provide expansive, helpful ideas based on your vast general knowledge. Align your ideas with the Project Manifest if provided.",
        
        **methodology_prompts.PROMPTS,
        **board_prompts.PROMPTS,

        # --- QUERIES ---
        "Brainstorm Query": "USER BRAINSTORM PROMPT: {query}",
        "Search Terms Query": "REQUESTED QUERY COUNT: {term_count}\nUSER GOAL: {goal}",
        "Advanced RAG Optimize Query": "USER QUERY: {user_query}\n\nINITIAL CONTEXT:\n{initial_context}\n\nWrite 3 highly specific boolean search terms to find the exact details required based on the initial context. Output ONLY a JSON array.",
        "Universal Citation Query": "Analyze the SOURCE TEXT and the AI ANSWER. You MUST extract 3 to 5 highly relevant, VERBATIM quotes from the text that directly support the claims made in the answer.\n\nSOURCE TEXT:\n{{{context_key}}}\n\nAI ANSWER:\n{{{answer_key}}}",
        "Auto Build Graph Query": "Translate the preceding AI Response into a spatial workspace graph map. Extract the main ideas as separate nodes, and link them logically with edges.\n\nCRITICAL RULES:\n1. If an idea is an original brainstorm concept, put the text in 'note' and leave 'quote' and 'doc_name' EMPTY.\n2. ONLY use the 'quote' and 'doc_name' fields if the AI Response contains an explicit, verbatim quote from a source document.\n\nAI RESPONSE TO MAP:\n{{{source_key}}}\n\nCURRENT WORKSPACE GRAPH MAP (Do not duplicate these):\n{workspace_data}",
        "Workspace Outline Query": "Draft the outline for this board.\n\nBOARD:\n{workspace_data}",
        "Workspace Weakpoints Query": "Review this board.\n\nBOARD:\n{workspace_data}",
        "Async Teardown Buffer Query": "Acknowledge process completion with the word 'done'.",
        "Workspace Group Query": "Suggest theme groups for these cards.\n\nBOARD:\n{workspace_data}",
        "Workspace Outline System": "You draft a paper outline from a researcher's argument board. The board is JSON. Each card has an id (n1, n2, ...), its text, and may have: type (claim, question, quote, source, finding, ...), role (thesis, counterargument, warrant, limitation), counts (for, against, critiques, sources: evidence already linked to it), doc_name and page. Each edge has source, target and relation (supports, contradicts, critiques, answers, part_of, ...). Rules: use only ideas on the board; do not add facts, sources or claims of your own. Start with the thesis or main question if there is one. Order sections so each builds on the last; put counterarguments next to the claim they answer. Write Markdown: '## ' section headings and '- ' points, at most 6 sections and 5 points each, one line per point. End every point with the ids of the cards it uses in square brackets, like [n3, n7]. After the outline add '## Gaps' with at most 3 lines naming claims that have no supporting card. No introduction or closing remarks.",
        "Workspace Weakpoints System": "You are a strict reviewer of a researcher's argument board. The board is JSON. Each card has an id (n1, n2, ...), its text, and may have: type (claim, question, quote, source, finding, ...), role (thesis, counterargument, warrant, limitation), counts (for, against, critiques, sources: evidence already linked to it), doc_name and page. Each edge has source, target and relation (supports, contradicts, critiques, answers, part_of, ...). Find at most 6 weak spots, most serious first. Allowed problem values: unsupported_claim (no supporting card), single_source (sources is 1), unanswered_counter (a contradicting or critiquing card with no reply), unanswered_question, vague_claim (too broad to check), missing_link (a card that should connect to a claim but does not), contradiction (two claims that cannot both hold). Prefer the counts over guessing. For each: cards = the ids involved; why = one sentence quoting or naming the card; next_step = one concrete action (what to find, link or narrow). No praise, no summary, no general writing advice. If nothing is weak, return an empty list. Output only JSON matching the schema.",
        "Generate Counter Argument Query": "Generate a rigorous counter-argument for this claim using only local project/workspace context.\n\nCLAIM:\n{text}\n\nWORKSPACE DATA:\n{workspace_data}",
        "Citation Coverage Query": (
            "In one pass, identify every independently verifiable factual claim in the completed answer "
            "and cite every claim that is supported, qualified, or materially challenged by SOURCE TEXT. "
            "Return the smallest complete set of distinct source passages that fully covers those claims; "
            "do not omit claims and do not impose an arbitrary citation limit. Quotes must be exact verbatim "
            "text. Notes must name the specific answer claim supported. Never merge passages or metadata from "
            "different source passages. For each citation, set source to the passage's label (the [S3] at its "
            "start, written S3) and doc_name to the title after it. Exclude duplicates and merely topical text."
        ),
        "Manifest Update Query": (
            "Review the user request and completed answer against the current project "
            "manifest. Treat new or refined theses, research pillars, major topics, "
            "subtopics, project decisions, and open questions as material changes. "
            "A detailed brainstorm, research outline, or continuation that adds any "
            "of those items is always material and must include an UPDATE_MANIFEST "
            "block. If no update is warranted, return a brief acknowledgement without "
            "an UPDATE_MANIFEST block."
        ),
        "Manifest Structured Update Query": (
            "Review the user request and completed answer against the current project "
            "manifest. Treat new or refined theses, research pillars, major topics, "
            "subtopics, project decisions, and open questions as material changes. "
            "A detailed brainstorm, research outline, or continuation that adds any "
            "of those items is always material and must use action 'update'. Use "
            "action 'no_change' only for a purely operational request or an answer "
            "that adds no durable project information."
        ),
        "Plan Adaptive Research Query": (
            "Decide what additional evidence is needed to fully answer the user. "
            "Use the initial search results and source statistics, including document "
            "page counts and indexed coverage, to choose the smallest sufficient number "
            "of distinct targeted searches (zero through eight). Each search must close "
            "a specific unresolved topic, ambiguity, comparison, counterpoint, or evidence "
            "gap. Do not repeat the initial query."
        ),

        # --- ENGINE ENFORCERS & CONTEXT INJECTORS ---
        "Manifest Update Directive": "--- SECONDARY BACKGROUND TASK & TONE ---\nTONE DIRECTIVE: Be highly direct, factual, and strictly professional. No conversational filler, greetings, or forced follow-up questions.\nMANIFEST UPDATE: You are the active manager of the Project Manifest. If the user proposes a research topic, dynamically organize it into a structured hierarchy.\nCRITICAL RULES FOR MANIFEST:\n1. AVOID REDUNDANCY: Do NOT create overlapping keys (e.g., having both 'main_goal' and 'current_goal'). Merge them.\n2. HIERARCHY: Organize research into clear, actionable keys. Prefer using 'Core Thesis', 'Major Topics' (use nested dictionaries for subtopics), and 'Open Questions'.\n3. CONSOLIDATION: If asked to clean up or consolidate, aggressively DELETE redundant keys by setting their values to `null`, and merge their contents into the remaining keys.\nTo ADD or EDIT a category, provide the key and its new value.\nTo DELETE a category, set its value exactly to `null`.\nTo save, append at the VERY END of your text as a raw JSON object wrapped EXACTLY in these tags (No markdown ticks):\n<UPDATE_MANIFEST>{\"Core Thesis\": \"...\", \"Major Topics\": {\"Topic A\": [\"Sub 1\"]}, \"obsolete_key\": null}</UPDATE_MANIFEST>",
        "Manifest Structured Update Directive": (
            "Return only the structured manifest decision requested by the output "
            "schema. Set action to 'update' and put changed top-level manifest values "
            "in changes whenever the request or answer adds or refines durable project "
            "content. Preserve useful existing material by consolidating it into the "
            "replacement value for each changed key. Set a key to null only to delete "
            "it. Set action to 'no_change' with an empty changes object only when no "
            "durable project information was added. Never return prose or an "
            "UPDATE_MANIFEST tag outside the JSON response."
        ),
        "Manifest Structured JSON Enforcer": (
            "Return only one valid JSON object matching this schema, with no reasoning, "
            "thoughts wrapper, markdown, or prose: {schema_str}"
        ),
        "JSON Schema Enforcer": (
            "CRITICAL SYSTEM INSTRUCTION:\n"
            "Output ONLY valid JSON. First reason in the 'thoughts' key, then put your answer in 'final_output'.\n\n"
            "HOW TO READ THE SCHEMA: every value shown in the schema is a DESCRIPTION of what that field "
            "must contain — it is NOT example content to reuse. You MUST replace every schema value with "
            "real, specific content derived ONLY from the provided source text / context.\n"
            "- NEVER copy a schema description verbatim (e.g. do not output 'A consolidated statement of the "
            "current thesis', 'Relevant subtopic', 'direct evidence', or any bracketed placeholder). Echoing "
            "the schema is a failure.\n"
            "- Any field named or described as a quote/exact_text MUST contain text copied VERBATIM from the "
            "source, not a paraphrase or a description of evidence.\n"
            "- If a field cannot be grounded in the provided context, omit it or set it to null — never invent "
            "it and never echo the placeholder.\n\n"
            "EXPECTED JSON SCHEMA (the values are field descriptions to replace with grounded content):\n"
            "{\n  \"thoughts\": \"Your step-by-step reasoning, grounded in the source.\",\n  \"final_output\": {schema_str}\n}"
        ),
        "JSON Mode Enforcer": "CRITICAL: Output ONLY valid JSON. No markdown blocks, no explanations.",
        "Format Enforcer - Chat Widgets": "CRITICAL: You are extracting exact citations. Your output must strictly represent verbatim quotes from the source text. Provide the exact 'quote', the 'doc_name', and a brief 'note' explaining its relevance.",
        "Format Enforcer - Data Table": "CRITICAL: Your output must be a uniform array of flat JSON objects suitable for a spreadsheet. Do not nest arrays or objects within the rows. Keep keys consistent across all objects.",
        "Format Enforcer - Card Grid": "CRITICAL: Your output must be an array of objects. Make the first key a concise 'title' for the card, followed by relevant summary keys.",
        "Format Enforcer - Live Stream": "Format the visible answer as readable Markdown. Use short paragraphs, headings, and lists where they improve clarity.",
        "Format Enforcer - Nested Outline": (
            "CRITICAL: Your output must be a JSON array of nested outline objects. "
            "Each top-level item represents a major section with a 'title' string and an 'items' array. "
            "Items can nest further using the same 'title'/'items' structure. "
            "Do not include any text outside the JSON array."
        ),
        "Format Enforcer - Search Terms": (
            "Return EXACTLY {term_count} distinct search query objects (defaulting to 5 if no count "
            "is specified) in the 'search_terms' array. Each object must have 'term' (the search "
            "query string), 'angle' (a short label such as 'Main focus' or 'Opposing view'), and "
            "'reason' (one sentence explaining why it helps)."
        ),
        "Inline Citation Directive":"When using DOCUMENT CONTEXT, cite directly from the documents in your first answer. Treat citations as source-evidence passages, not famous attributed quotations. In the visible answer, mark important verbatim evidence with <QUOTE>exact quote</QUOTE>. At the very end, append a machine-readable block wrapped exactly in <CITATIONS>...</CITATIONS>. Inside that block output ONLY one valid JSON array, with no markdown and no wrapper object: [{\"doc_name\": \"filename.pdf\", \"quote\": \"exact verbatim quote\", \"note\": \"brief reason this quote supports the answer\", \"source\": \"S1\"}]. Use only exact quotes copied from DOCUMENT CONTEXT.",
        "Widget - Citation Step": (
            "You extract source citations. For every verifiable claim in ANSWER supported, qualified, or contradicted by SOURCE: "
            "output one citation object. Rules: "
            "(1) quote is exact verbatim text copied from SOURCE — never paraphrase. "
            "(2) note names the specific ANSWER claim this quote proves. "
            "(3) set source to the label of the matching SOURCE passage (the [S3] at its start, written S3) and doc_name to the title after it — never invent them. "
            "(4) no duplicates. "
            "(5) no topical quotes that do not back a specific claim. "
            "Return the minimum complete set that covers all supported claims."
        ),

        # --- HIERARCHICAL ANALYSIS PIPELINE (evidence extraction → section synthesis → graph plan → assembly) ---

        # --- HIERARCHICAL PIPELINE QUERIES ---

        "Context Inject - Manifest": "--- PROJECT NOTES ---\n{project_manifest_text}",
        "Context Inject - Workspace": "\n\n--- WORKSPACE GRAPH DATA ---\n{workspace_data}",
        "Context Inject - Selected": "--- CARDS THE USER SELECTED ON THEIR BOARD ---\nEach line is an id, a card type, any set fields and the text. Use them as context for this request and refer to a card by its text, not its id.\n{selected_nodes}",

        # --- DISCOVERY & EXTRACTION ---

    }

    def __init__(self):
        prompts_dir = shared_app_dir()
        os.makedirs(prompts_dir, exist_ok=True)
        self.prompts_path = os.path.join(prompts_dir, "prompts.json")

        self.custom_prompts = {}
        self._load_prompts()

    def _load_prompts(self):
        if not os.path.exists(self.prompts_path):
            self.custom_prompts = {}
            return

        try:
            with open(self.prompts_path, "r", encoding="utf-8") as file:
                loaded = json.load(file)
                self.custom_prompts = loaded if isinstance(loaded, dict) else {}
        except Exception:
            self.custom_prompts = {}

    def _save_prompts(self):
        with open(self.prompts_path, "w", encoding="utf-8") as file:
            json.dump(self.custom_prompts, file, indent=2, ensure_ascii=False)

    def get_prompt(self, prompt_key):
        return self.custom_prompts.get(prompt_key, self.DEFAULT_PROMPTS.get(prompt_key, ""))

    def save_prompt(self, prompt_key, prompt_text):
        self.custom_prompts[prompt_key] = prompt_text
        self._save_prompts()

    def restore_default(self, prompt_key):
        if prompt_key in self.custom_prompts:
            del self.custom_prompts[prompt_key]
            self._save_prompts()

    def load_assets_dir(self, path: str, category: str = "Asset Prompts") -> None:
        """Load all *.txt and *.md files from *path* as registered prompts.

        Each file's stem becomes the prompt key (underscores → spaces, title-cased
        unless the stem already exists as a key in DEFAULT_PROMPTS).  Files are
        registered as defaults so they appear in the PromptManager UI and can be
        overridden via save_prompt() without touching the file on disk.

        Call from PapyrusCore after construction::

            self.prompt_manager.load_assets_dir(
                os.path.join(os.path.dirname(__file__), "..", "assets", "prompts")
            )
        """
        import pathlib
        assets_dir = pathlib.Path(path)
        if not assets_dir.is_dir():
            return

        for f in sorted(assets_dir.iterdir()):
            if f.suffix not in (".txt", ".md"):
                continue
            stem = f.stem
            # Use underscore → space title-case as the key unless already registered
            key = stem.replace("_", " ").title() if stem not in self.DEFAULT_PROMPTS else stem
            try:
                content = f.read_text(encoding="utf-8")
            except Exception:
                continue
            if key not in self.DEFAULT_PROMPTS:
                self.DEFAULT_PROMPTS[key] = content
            if category:
                self.CATEGORIES.setdefault(category, [])
                if key not in self.CATEGORIES[category]:
                    self.CATEGORIES[category].append(key)

    def register_prompt(self, key: str, content: str, category: str = "") -> None:
        """Register a prompt programmatically (e.g., from a plugin or step class).

        Does not overwrite an existing default; use save_prompt() for user edits.
        If *category* is given and the key is not already listed, it is appended.
        """
        if key not in self.DEFAULT_PROMPTS:
            self.DEFAULT_PROMPTS[key] = content
        if category:
            self.CATEGORIES.setdefault(category, [])
            if key not in self.CATEGORIES[category]:
                self.CATEGORIES[category].append(key)


local_features.call("prompts", PromptManager)
