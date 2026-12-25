"""Small real documents and a real Methodology Library for the methodology tests."""
import os
import re
import zipfile
from types import SimpleNamespace

from core.services.extraction.pdf_layout_parser import DocumentParserRegistry
from core.registries.research_stage_registry import default_registry
from core.registries.source_format_registry import SourceFormatRegistry, SourceFormatSpec
from core.services.methodology.document_reader import DocumentReader
from core.services.methodology.library import MethodologyLibrary
from core.services.methodology.service import MethodologyService

ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "methodology")
CONTAINER = ('<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
             '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')

INTERVIEWS = ("Interview questions should be open ended so that participants describe their experience in their own words. "
              "Avoid leading questions, and pilot the interview guide with two people before collecting data. ")
SAMPLING = ("Purposive sampling selects participants because they have experience relevant to the research question. "
            "Stop recruiting when new interviews no longer change the themes, which is called saturation. ")
ARCHIVES = ("Archival research begins with provenance: ask who created the record, for what purpose, and what is missing. "
            "Compare independent records before treating a claim about the past as established. ")
STATUTES = ("Legal research starts with the primary authority. Read the statute in full, then trace how courts have "
            "interpreted each contested term, and update every authority before relying on it. ")


def write_epub(path, title, chapters, author="A. Writer", extra=None):
    """``chapters``: [(heading, [paragraph, ...])]."""
    items = "".join(f'<item id="c{i}" href="c{i}.xhtml" media-type="application/xhtml+xml"/>' for i in range(len(chapters)))
    spine = "".join(f'<itemref idref="c{i}"/>' for i in range(len(chapters)))
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", CONTAINER)
        for name, data in (extra or {}).items():
            z.writestr(name, data)
        z.writestr("OEBPS/content.opf",
                   '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" xmlns:dc="http://purl.org/dc/elements/1.1/">'
                   f'<metadata><dc:title>{title}</dc:title><dc:creator>{author}</dc:creator></metadata>'
                   f'<manifest>{items}</manifest><spine>{spine}</spine></package>')
        for i, (heading, paragraphs) in enumerate(chapters):
            z.writestr(f"OEBPS/c{i}.xhtml", f'<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>{heading}</h1>'
                       + "".join(f"<p>{p}</p>" for p in paragraphs) + "</body></html>")
    return str(path)


def write_pdf(path, pages, **save):
    import fitz
    with fitz.open() as document:
        for text in pages:
            page = document.new_page()
            if text:
                page.insert_textbox(fitz.Rect(60, 60, 540, 780), text, fontsize=11)
        document.save(str(path), **save)
    return str(path)


def interview_guide(folder, name="interviews.epub"):
    return write_epub(os.path.join(str(folder), name), "Interview Guide",
                      [("Asking questions", [INTERVIEWS * 2]), ("Choosing participants", [SAMPLING * 2])])


def archive_guide(folder, name="archives.epub"):
    return write_epub(os.path.join(str(folder), name), "Archive Guide", [("Reading records", [ARCHIVES * 2])])


class Embedder:
    """Bag-of-words vectors: deterministic, offline, and similar for shared words."""
    ai_enabled = True

    def __init__(self, model="test-embed"):
        self.model, self.calls, self.broken = model, 0, False

    def _embedding_model_name(self):
        return self.model

    def _vector(self, text):
        import zlib
        out = [0.0] * 256
        for word in re.findall(r"[a-z]{4,}", text.lower()):
            out[zlib.crc32(word[:6].encode()) % 256] += 1.0
        return out if any(out) else [1e-6] * 256

    def get_document_embeddings(self, texts):
        self.calls += len(texts)
        return [self._vector(t) for t in texts]

    def get_query_embedding(self, text):
        if self.broken:
            raise ConnectionError("model stopped")
        return self._vector(text)


def reader():
    from core.services.extraction.formats.plaintext_parser import PlainTextParser
    from core.services.extraction.section_structure_extractor import SectionStructureExtractor
    from core.services.extraction.semantic_block_service import SemanticBlockService
    formats, parsers, text = SourceFormatRegistry(), DocumentParserRegistry(), PlainTextParser()
    parsers.register(text.provider_id, text.parse)
    for kind, provider in (("pdf", "pymupdf_layout"), ("epub", "epub"), ("txt", text.provider_id)):
        formats.register(SourceFormatSpec(source_type=kind, label=kind, category="document", extensions=[f".{kind}"],
                                          parser_provider_id=provider))
    return DocumentReader(formats, parsers, SectionStructureExtractor(SemanticBlockService()))


def make_service(folder, *, llm=None, assets=None, projects=None, reranker=None):
    library = MethodologyLibrary(os.path.join(str(folder), "methodology"), reader())
    return MethodologyService(library, str(assets or os.path.join(str(folder), "no-assets")), default_registry(),
                              llm_manager=llm, reranker=reranker, projects=projects)


class Projects:
    """The two ProjectManager calls the service uses."""

    def __init__(self, path="project.papyrus"):
        self.project_filepath, self.data = path, {}

    def get_metadata(self, key, default=None):
        return self.data.get(key, default)

    def set_metadata(self, key, value):
        self.data[key] = value


def pack_service(service):
    from core.services.methodology.pack import PACK_CATEGORY
    from core.services.packs.pack_service import PackService
    packs = PackService()
    packs.register_category_handler(PACK_CATEGORY, service.pack_handler())
    packs.failures = []
    packs.operation_failed.connect(packs.failures.append)
    return packs


def step_context(service, state, llm=None, limit=8192):
    from core.prompt_manager import PromptManager
    prompts = SimpleNamespace(get_prompt=lambda key: PromptManager.DEFAULT_PROMPTS.get(key, ""))
    roles = SimpleNamespace(resolve_role=lambda role: "model", max_context_tokens_for_model=lambda model, role="": limit)
    return SimpleNamespace(state=state, methodology_service=service, prompt_manager=prompts, model_role_service=roles,
                           llm_manager=llm, is_aborted=lambda: False)
