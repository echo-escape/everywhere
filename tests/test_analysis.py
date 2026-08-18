from __future__ import annotations

from knowledge_worker.analysis import analyze_text
from knowledge_worker.domain import AnalysisResult


class RecordingModel:
    def __init__(self) -> None:
        self.inputs: list[str] = []

    def analyze(self, text: str) -> AnalysisResult:
        self.inputs.append(text)
        index = len(self.inputs)
        return AnalysisResult(title_zh=f"标题{index}", summary_zh=f"摘要{index}")


def test_multi_chunk_analysis_makes_one_final_synthesis_call() -> None:
    model = RecordingModel()

    result = analyze_text("abcdefgh", model_client=model, max_text_chars=4)

    assert len(model.inputs) == 3
    assert "摘要1" in model.inputs[-1]
    assert "摘要2" in model.inputs[-1]
    assert result.title_zh == "标题3"
