import { useEffect, useState } from "react";

const MIN_WORDS = 15;
const LEVEL_STYLE = {
  HIGH: "bg-emerald-600 text-white",
  MEDIUM: "bg-amber-500 text-white",
  LOW: "bg-red-600 text-white",
  INSUFFICIENT_EVIDENCE: "bg-stone-500 text-white",
};
const LAYER_NAME = {
  source: "Lớp 1 · Nguồn",
  language: "Lớp 2 · Ngôn ngữ",
  factcheck: "Lớp 3 · Kiểm chứng",
  crosssource: "Lớp 4 · Đối chiếu chéo",
};
const STATUS_VI = {
  scored: "Đã chấm",
  not_applicable: "Không áp dụng",
  no_match: "Không tìm thấy",
  error: "Lỗi / chưa cài",
};
const STANCE_STYLE = {
  SUPPORT: "bg-emerald-100 text-emerald-800",
  REFUTE: "bg-red-100 text-red-800",
  NEUTRAL: "bg-stone-200 text-stone-700",
  provenance_match: "bg-sky-100 text-sky-800",
};

const countWords = (s) => (s.trim() ? s.trim().split(/\s+/).length : 0);

function errorMessage(body, status) {
  if (body && Array.isArray(body.detail)) {
    return body.detail.map((d) => String(d.msg || "").replace(/^Value error, /, "")).join("; ");
  }
  if (body && body.detail) return String(body.detail);
  return `Lỗi máy chủ (HTTP ${status})`;
}

export default function App() {
  const [health, setHealth] = useState(null);
  const [inputType, setInputType] = useState("url");
  const [url, setUrl] = useState("");
  const [text, setText] = useState("");
  const [scenario, setScenario] = useState("auto");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null);

  useEffect(() => {
    fetch("/api/v1/health")
      .then((r) => r.json())
      .then(setHealth)
      .catch(() => setError("Không kết nối được backend. Hãy chạy: uvicorn backend.main:app --reload"));
  }, []);

  const words = countWords(text);
  const canSubmit = !loading && (inputType === "url" ? url.trim().length > 0 : words >= MIN_WORDS);

  async function submit(e) {
    e.preventDefault();
    setLoading(true);
    setError("");
    setResult(null);
    const body = inputType === "url" ? { input_type: "url", url: url.trim() } : { input_type: "text", text };
    const qs = health?.mock_mode ? `?mock_scenario=${encodeURIComponent(scenario)}` : "";
    try {
      const r = await fetch(`/api/v1/analyze${qs}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const j = await r.json().catch(() => null);
      if (!r.ok) setError(errorMessage(j, r.status));
      else setResult(j);
    } catch {
      setError("Không gửi được yêu cầu tới backend.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="mx-auto max-w-3xl px-4 py-8">
      <header className="mb-6">
        <h1 className="text-2xl font-semibold tracking-tight">Hỗ trợ đánh giá độ tin cậy thông tin</h1>
        <p className="mt-1 text-sm text-stone-600">
          Hệ thống đưa ra điểm tin cậy kèm bằng chứng, không phán quyết thật/giả.
        </p>
      </header>

      {health?.mock_mode && (
        <div className="mb-4 rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          <strong>Chế độ giả lập (MOCK_MODE=1).</strong> Kết quả là dữ liệu mẫu để dựng giao diện, không phải phân tích thật.
        </div>
      )}

      <form onSubmit={submit} className="rounded-xl border border-stone-200 bg-white p-4 shadow-sm">
        <div className="mb-3 flex gap-2" role="tablist">
          {[
            ["url", "Dán URL"],
            ["text", "Dán văn bản"],
          ].map(([k, label]) => (
            <button
              key={k}
              type="button"
              role="tab"
              aria-selected={inputType === k}
              onClick={() => setInputType(k)}
              className={`rounded-md px-3 py-1.5 text-sm font-medium ${
                inputType === k ? "bg-stone-900 text-white" : "bg-stone-100 text-stone-700 hover:bg-stone-200"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {inputType === "url" ? (
          <input
            type="url"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://..."
            className="w-full rounded-md border border-stone-300 px-3 py-2 text-sm focus:border-stone-900 focus:outline-none"
          />
        ) : (
          <div>
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              rows={6}
              placeholder={`Dán đoạn tin cần kiểm tra (tối thiểu ${MIN_WORDS} từ)`}
              className="w-full rounded-md border border-stone-300 px-3 py-2 text-sm focus:border-stone-900 focus:outline-none"
            />
            <p className={`mt-1 text-xs ${words >= MIN_WORDS ? "text-stone-500" : "text-red-600"}`}>
              {words} từ (tối thiểu {MIN_WORDS})
            </p>
          </div>
        )}

        <div className="mt-3 flex flex-wrap items-center gap-3">
          {health?.mock_mode && (
            <label className="flex items-center gap-2 text-sm text-stone-700">
              Kịch bản mock
              <select
                value={scenario}
                onChange={(e) => setScenario(e.target.value)}
                className="rounded-md border border-stone-300 bg-white px-2 py-1 text-sm"
                title={health.mock_scenarios?.[scenario]}
              >
                {Object.keys(health.mock_scenarios || {}).map((k) => (
                  <option key={k} value={k}>
                    {k}
                  </option>
                ))}
              </select>
            </label>
          )}
          <button
            type="submit"
            disabled={!canSubmit}
            className="ml-auto rounded-md bg-stone-900 px-4 py-2 text-sm font-medium text-white disabled:cursor-not-allowed disabled:bg-stone-400"
          >
            {loading ? "Đang phân tích…" : "Kiểm tra"}
          </button>
        </div>
        {health?.mock_mode && <p className="mt-2 text-xs text-stone-500">{health.mock_scenarios?.[scenario]}</p>}
      </form>

      {error && (
        <div className="mt-4 rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800">{error}</div>
      )}
      {result && <Result r={result} />}
    </div>
  );
}

function Result({ r }) {
  const o = r.overall;
  return (
    <section className="mt-6 space-y-4">
      {o.contradiction_banner && (
        <div className="rounded-lg border-2 border-red-500 bg-red-50 px-4 py-3 text-sm text-red-900">
          <strong>Cảnh báo mâu thuẫn:</strong> có {r.layers.crosssource.refuting_sources_count} nguồn báo chính thống
          độc lập đưa tin bác bỏ. Xem bài đính chính ở Lớp 4 bên dưới.
        </div>
      )}

      <div className="rounded-xl border border-stone-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-center gap-3">
          <span className={`rounded-full px-3 py-1 text-sm font-semibold ${LEVEL_STYLE[o.trust_level]}`}>
            {o.trust_label_vi}
          </span>
          {o.score !== null && <span className="text-3xl font-semibold tabular-nums">{o.score.toFixed(2)}</span>}
          {o.content_unverified && (
            <span className="rounded-full border border-amber-400 bg-amber-50 px-3 py-1 text-xs font-medium text-amber-900">
              {o.unverified_badge_vi}
            </span>
          )}
          {o.override_triggered && (
            <span className="rounded-full border border-red-400 bg-red-50 px-3 py-1 text-xs font-medium text-red-800">
              Khớp nhận định đã bị bác bỏ
            </span>
          )}
        </div>
        <p className="mt-3 text-sm leading-relaxed text-stone-700">{o.summary_explanation}</p>
        {r.extracted_metadata && (
          <p className="mt-3 text-xs text-stone-500">
            {r.extracted_metadata.title} · {r.extracted_metadata.domain} · {r.extracted_metadata.publish_date}
          </p>
        )}
        <details className="mt-3 text-xs text-stone-500">
          <summary className="cursor-pointer">Chi tiết kỹ thuật</summary>
          <div className="mt-2 space-y-1 tabular-nums">
            <div>
              Trọng số áp dụng:{" "}
              {Object.entries(o.applied_weights)
                .map(([k, v]) => `${k} ${v}`)
                .join(" · ")}
            </div>
            <div>Điểm thô: {o.score_raw ?? "—"} · Khóa trần: {o.caps_applied.join(", ") || "không"}</div>
            <div>
              Thời gian: tải {r.timing_ms.fetch_ms} ms · phân tích {r.timing_ms.analysis_ms} ms · tổng {r.timing_ms.total_ms} ms
            </div>
            <div>Mã yêu cầu: {r.request_id}</div>
          </div>
        </details>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        {Object.entries(r.layers).map(([k, layer]) => (
          <LayerCard key={k} name={LAYER_NAME[k]} layer={layer} weight={o.applied_weights[k]} />
        ))}
      </div>
    </section>
  );
}

function LayerCard({ name, layer, weight }) {
  const active = layer.status === "scored";
  return (
    <div className={`rounded-xl border bg-white p-4 shadow-sm ${active ? "border-stone-200" : "border-dashed border-stone-300"}`}>
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold">{name}</h3>
        <span className="text-xs text-stone-500">{STATUS_VI[layer.status]}</span>
      </div>
      <div className="mt-1 flex items-baseline gap-2">
        <span className="text-xl font-semibold tabular-nums">{active ? layer.score.toFixed(2) : "—"}</span>
        {active && <span className="text-xs text-stone-500">trọng số {weight}</span>}
      </div>
      {layer.provenance_matched && (
        <p className="mt-1 text-xs text-sky-800">
          Trùng gần nguyên văn 1 bài báo gốc
          {layer.independent_sources_count < 2 ? " · chưa có nguồn độc lập thứ 2" : ""}
        </p>
      )}
      {layer.independent_sources_count > 0 && !(layer.provenance_matched && layer.independent_sources_count < 2) && (
        <p className="mt-1 text-xs text-stone-600">
          {layer.independent_sources_count} nguồn độc lập · {layer.supporting_sources_count} xác nhận ·{" "}
          {layer.refuting_sources_count} bác bỏ
        </p>
      )}
      <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-stone-700">
        {layer.reasons.map((x, i) => (
          <li key={i}>{x}</li>
        ))}
      </ul>
      {layer.evidences.length > 0 && (
        <ul className="mt-3 space-y-2 border-t border-stone-100 pt-2">
          {layer.evidences.map((e, i) => (
            <li key={i} className="text-xs">
              {e.stance && (
                <span className={`mr-1 rounded px-1.5 py-0.5 font-medium ${STANCE_STYLE[e.stance]}`}>{e.stance}</span>
              )}
              {e.verdict && <span className="mr-1 rounded bg-red-100 px-1.5 py-0.5 font-medium text-red-800">{e.verdict}</span>}
              {e.url ? (
                <a href={e.url} target="_blank" rel="noreferrer" className="text-stone-900 underline">
                  {e.title || e.url}
                </a>
              ) : (
                <span>{e.title}</span>
              )}
              <span className="text-stone-500">
                {e.source_name ? ` · ${e.source_name}` : ""}
                {e.similarity != null ? ` · tương đồng ${e.similarity.toFixed(2)}` : ""}
                {e.claim_id ? ` · ${e.claim_id}` : ""}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
