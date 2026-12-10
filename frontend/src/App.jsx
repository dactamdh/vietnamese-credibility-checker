import { useEffect, useRef, useState } from "react";

const MIN_WORDS = 5; // tối thiểu để gửi
const L2_MIN_WORDS = 15; // dưới mức này hệ thống không đánh giá cách viết (Lớp 2)
const LEVEL_STYLE = {
  HIGH: "bg-emerald-600 text-white",
  MEDIUM: "bg-amber-500 text-white",
  LOW: "bg-red-600 text-white",
  INSUFFICIENT_EVIDENCE: "bg-stone-500 text-white",
};
const LAYER_NAME = {
  source: "Lớp 1 · Nguồn",
  language: "Lớp 2 · Cách trình bày",
  factcheck: "Lớp 3 · Kiểm chứng",
  crosssource: "Lớp 4 · Đối chiếu chéo",
};
// Chú thích dưới tên lớp (chốt 02/12): tránh người dùng đọc điểm Lớp 2 thấp thành "tin này sai".
const LAYER_NOTE = {
  language: "Đánh giá dựa trên cách viết, không kiểm tra nội dung đúng hay sai",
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

const STANCE_VI = {
  SUPPORT: "Xác nhận",
  REFUTE: "Bác bỏ",
  NEUTRAL: "Trung lập",
  provenance_match: "Bài gốc",
};
const LAYER_SHORT = {
  source: "Nguồn",
  language: "Cách trình bày",
  factcheck: "Kiểm chứng",
  crosssource: "Đối chiếu chéo",
};
const CAPS_VI = {
  override_L3: "Khóa ở mức THẤP do khớp nhận định đã kiểm chứng là SAI (Lớp 3)",
  unverified_cap:
    "Không vượt quá mức TRUNG BÌNH vì chưa đối chiếu được nội dung",
  "v4.1_refute_block_high": "Không được mức CAO vì có nguồn báo chí bác bỏ",
  "v4.1_refute_multi_source_cap":
    "Khóa ở mức THẤP vì có từ 2 nguồn báo chí độc lập bác bỏ",
  source_lock:
    "Khóa ở mức THẤP vì tên miền bị cảnh báo, giả dạng báo chính thống, dùng địa chỉ IP hoặc đường link không tồn tại (Lớp 1)",
};
// Kết quả tải trang (layers.source.fetch_status, 10/12): trang chặn tải tự động / tạm lỗi thì người dùng có thể tự mở
// link rồi dán tiêu đề + sapo; link không tồn tại thì KHÔNG nhận nội dung dán.
const PASTE_OK = ["blocked", "unavailable"];
const PASTED = "nguoi_dung_dan";

// Thang /100 cho người dùng (backend vẫn tính 0–1). Điểm tổng và ngưỡng lấy NGUYÊN từ backend (overall.score_100,
// overall.level_thresholds) nên giao diện không giữ bản sao ngưỡng nào; DEFAULT_LEVELS chỉ dự phòng cho backend cũ.
const DEFAULT_LEVELS = { high: 70, medium: 40 };
const to100 = (x) => Math.round(x * 100);
// Màu chữ theo mức (góp ý 03/12): đỏ = thấp, vàng = trung bình, xanh lá = cao. Dùng sắc vàng đậm để đủ tương phản trên nền trắng.
const SCORE_TEXT = {
  HIGH: "text-emerald-600",
  MEDIUM: "text-amber-600",
  LOW: "text-red-600",
};
// Điểm từng lớp tô theo mức diễn giải RIÊNG của lớp (layer.band, 06/12), không theo ngưỡng điểm tổng: trước đây thẻ
// Lớp 2 được 70 điểm sẽ hiện xanh ngay cạnh câu "có nhiều nét giống các bài đăng bị gắn nhãn không đáng tin".
const BAND_TEXT = {
  tin_cay: "text-emerald-700",
  trung_tinh: "text-amber-700",
  canh_bao: "text-red-700",
};

// Làm tròn một dãy số sao cho tổng đúng bằng `total` (phương pháp phần dư lớn nhất),
// để các phần đóng góp hiển thị cộng lại khớp đúng điểm tổng.
function roundToTotal(values, total) {
  const floors = values.map(Math.floor);
  let left = total - floors.reduce((a, b) => a + b, 0);
  const order = values
    .map((v, i) => [v - Math.floor(v), i])
    .sort((a, b) => b[0] - a[0]);
  for (const [, i] of order) {
    if (left <= 0) break;
    floors[i] += 1;
    left -= 1;
  }
  return floors;
}

// Số thập phân kiểu Việt Nam: 0,63 thay vì 0.63
const fmt = (x, digits = 2) =>
  x == null
    ? "—"
    : x.toLocaleString("vi-VN", {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
      });

// Chỉ đếm cụm có ít nhất 1 chữ cái/chữ số (khớp count_words() ở backend): emoji, "..." đứng riêng không tính.
const countWords = (s) =>
  s.split(/\s+/).filter((t) => /[\p{L}\p{N}]/u.test(t)).length;

function errorMessage(body, status) {
  if (body && Array.isArray(body.detail)) {
    // Lỗi do backend tự viết có tiền tố "Value error, " (đã là tiếng Việt); lỗi mặc định của Pydantic là tiếng Anh
    // nên thay bằng câu tiếng Việt chung.
    return body.detail
      .map((d) =>
        String(d.msg || "").startsWith("Value error, ")
          ? d.msg.replace(/^Value error, /, "")
          : `Dữ liệu gửi lên không hợp lệ (trường ${(d.loc || []).slice(-1)[0] ?? "?"})`,
      )
      .join("; ");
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
  const [backendDown, setBackendDown] = useState(false);
  const [lastUrl, setLastUrl] = useState(""); // URL của lần kiểm tra gần nhất, dùng khi dán nội dung thay cho trang
  const inflight = useRef(null);
  const urlRef = useRef(null);
  const textRef = useRef(null);

  useEffect(() => {
    fetch("/api/v1/health")
      .then((r) => r.json())
      .then(setHealth)
      .catch(() => setBackendDown(true));
  }, []);

  const words = countWords(text);
  const canSubmit =
    !loading &&
    (inputType === "url" ? url.trim().length > 0 : words >= MIN_WORDS);

  // Đổi giữa "Dán URL" và "Dán văn bản": hủy yêu cầu đang chạy (nếu có), xóa kết quả/lỗi cũ VÀ xóa nội dung đã
  // dán ở cả hai ô (chốt 05/12), để mỗi lần đổi chức năng là một lần kiểm tra mới, không sót URL/văn bản cũ.
  function switchTab(k) {
    if (k === inputType) return;
    inflight.current?.abort();
    inflight.current = null;
    setLoading(false);
    setResult(null);
    setError("");
    setUrl("");
    setText("");
    setInputType(k);
    // Kịch bản giả lập không có nghĩa với loại đầu vào mới (vd "Chép nguyên văn" với URL) -> về "Tự động"
    if (!health?.mock_scenarios?.[scenario]?.ap_dung?.includes(k))
      setScenario("auto");
  }

  // Nút "Xóa" (10/12): xóa ô đang nhập cùng kết quả cũ rồi đặt con trỏ vào ô, để dán ngay link/văn bản mới.
  function clearInput() {
    inflight.current?.abort();
    inflight.current = null;
    setLoading(false);
    setResult(null);
    setError("");
    if (inputType === "url") {
      setUrl("");
      urlRef.current?.focus();
    } else {
      setText("");
      textRef.current?.focus();
    }
  }

  function submit(e) {
    e.preventDefault();
    if (inputType === "url") setLastUrl(url.trim());
    run(
      inputType === "url"
        ? { input_type: "url", url: url.trim() }
        : { input_type: "text", text },
    );
  }

  // Trang chặn tải tự động: gửi lại CÙNG đường link kèm tiêu đề + sapo người dùng dán (backend: source.use_pasted).
  function submitPasted(pasted) {
    run({ input_type: "url", url: lastUrl, text: pasted });
  }

  async function run(body) {
    inflight.current?.abort();
    const ctrl = new AbortController();
    inflight.current = ctrl;
    setLoading(true);
    setError("");
    setResult(null);
    const qs = health?.mock_mode
      ? `?mock_scenario=${encodeURIComponent(scenario)}`
      : "";
    try {
      const r = await fetch(`/api/v1/analyze${qs}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
        signal: ctrl.signal,
      });
      const j = await r.json().catch(() => null);
      if (!r.ok) setError(errorMessage(j, r.status));
      else setResult(j);
    } catch (err) {
      if (err.name === "AbortError") return;
      setError("Không gửi được yêu cầu tới backend.");
    } finally {
      if (inflight.current === ctrl) {
        inflight.current = null;
        setLoading(false);
      }
    }
  }

  return (
    <div className="mx-auto max-w-3xl px-4 py-8">
      <header className="mb-6">
        <h1 className="text-2xl font-semibold tracking-tight">
          Hỗ trợ đánh giá độ tin cậy thông tin
        </h1>
        <p className="mt-1 text-sm text-stone-600">
          Hệ thống đưa ra điểm tin cậy kèm bằng chứng, không phán quyết
          thật/giả.
        </p>
      </header>

      {backendDown && (
        <div className="mb-4 rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800">
          Không kết nối được máy chủ phân tích. Hãy chạy lệnh{" "}
          <code>python -m uvicorn backend.main:app --reload</code> ở thư mục gốc
          dự án rồi tải lại trang.
        </div>
      )}

      {health?.mock_mode && (
        <div className="mb-4 rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          <strong>Chế độ giả lập (MOCK_MODE=1).</strong> Kết quả là dữ liệu mẫu
          để dựng giao diện, không phải phân tích thật.
        </div>
      )}

      <form
        onSubmit={submit}
        className="rounded-xl border border-stone-200 bg-white p-4 shadow-sm"
      >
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
              onClick={() => switchTab(k)}
              className={`rounded-md px-3 py-1.5 text-sm font-medium ${
                inputType === k
                  ? "bg-stone-900 text-white"
                  : "bg-stone-100 text-stone-700 hover:bg-stone-200"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {inputType === "url" ? (
          <div className="relative">
            <input
              ref={urlRef}
              type="url"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://..."
              className="w-full rounded-md border border-stone-300 py-2 pl-3 pr-28 text-sm focus:border-stone-900 focus:outline-none"
            />
            {url && (
              <ClearButton
                onClick={clearInput}
                label="Xóa đường link"
                className="top-1/2 -translate-y-1/2"
              />
            )}
          </div>
        ) : (
          <div>
            <div className="relative">
              <textarea
                ref={textRef}
                value={text}
                onChange={(e) => setText(e.target.value)}
                rows={6}
                placeholder={`Dán đoạn tin cần kiểm tra, kể cả tít báo hay tin một dòng (tối thiểu ${MIN_WORDS} từ)`}
                className="w-full rounded-md border border-stone-300 py-2 pl-3 pr-28 text-sm focus:border-stone-900 focus:outline-none"
              />
              {text && (
                <ClearButton
                  onClick={clearInput}
                  label="Xóa văn bản"
                  className="top-2"
                />
              )}
            </div>
            <p
              className={`mt-1 text-xs ${words >= MIN_WORDS ? "text-stone-500" : "text-red-600"}`}
            >
              {words} từ
              {words < MIN_WORDS
                ? ` (cần tối thiểu ${MIN_WORDS} từ)`
                : words < L2_MIN_WORDS
                  ? ` · dưới ${L2_MIN_WORDS} từ nên hệ thống sẽ không đánh giá được cách viết`
                  : ""}
            </p>
          </div>
        )}

        <div className="mt-3 flex flex-wrap items-center gap-3">
          {health?.mock_mode && (
            <label className="flex items-center gap-2 text-sm text-stone-700">
              Kịch bản giả lập
              <select
                value={scenario}
                onChange={(e) => setScenario(e.target.value)}
                className="rounded-md border border-stone-300 bg-white px-2 py-1 text-sm"
              >
                {Object.entries(health.mock_scenarios || {})
                  .filter(([, v]) => v.ap_dung?.includes(inputType))
                  .map(([k, v]) => (
                    <option key={k} value={k}>
                      {v.nhan}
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
      </form>

      {error && (
        <div className="mt-4 rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-800">
          {error}
        </div>
      )}
      {result && <Result r={result} onPaste={submitPasted} />}
    </div>
  );
}

// Câu giải thích từ backend đánh dấu ý cần nhấn mạnh bằng **...** (overall.summary_marked, 10/12): in đậm phần đó.
function Marked({ text }) {
  return String(text || "")
    .split(/\*\*(.+?)\*\*/g)
    .map((part, i) =>
      i % 2 ? (
        <strong key={i} className="font-semibold text-stone-900">
          {part}
        </strong>
      ) : (
        part
      ),
    );
}

// Lý do trên thẻ từng lớp: dòng cảnh báo tô đỏ đậm, dòng "Cách tính điểm" đậm (10/12).
const reasonStyle = (x) =>
  /^(Cảnh báo|Đường link không dẫn|Không tải được trang)/.test(x)
    ? "font-medium text-red-800"
    : /^Cách tính/.test(x)
      ? "font-medium text-stone-900"
      : "";

function ClearButton({ onClick, label, className = "" }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      title={`${label} và kết quả cũ`}
      className={`absolute right-2 inline-flex items-center rounded-md border border-stone-300 bg-stone-100 px-2.5 py-1 text-xs font-semibold text-stone-800 shadow-sm hover:border-red-300 hover:bg-red-50 hover:text-red-700 ${className}`}
    >
      Xóa nội dung
    </button>
  );
}

// Ô dán nội dung khi trang chặn tải tự động (10/12). Hệ thống không lách cơ chế chặn của báo: người dùng tự mở link,
// tự xác nhận bài có tồn tại, rồi dán tiêu đề + sapo. Kết quả ghi rõ "nội dung do người dùng dán".
function PasteFallback({ onSubmit }) {
  const [t, setT] = useState("");
  const n = countWords(t);
  const ok = n >= L2_MIN_WORDS;
  return (
    <div className="mt-4 rounded-lg border-2 border-sky-300 bg-sky-50 px-4 py-3 text-sm text-sky-950">
      <p className="text-base font-semibold">Cách chấm tiếp bài này</p>
      <ol className="mt-2 list-decimal space-y-1 pl-5 text-[13px] leading-relaxed">
        <li>
          <strong>Mở đường link bằng trình duyệt</strong> (Chrome, Edge…).
        </li>
        <li>
          Nếu trình duyệt báo không tìm thấy trang:{" "}
          <strong className="text-red-700">đừng dùng link này làm nguồn</strong>
          , vì nó không dẫn tới bài viết nào.
        </li>
        <li>
          Nếu thấy bài viết: chép <strong>tiêu đề</strong> (dòng đầu) và{" "}
          <strong>đoạn mở đầu (sapo)</strong> của chính bài đó rồi dán vào ô
          dưới. <strong>Không dán tin nhắn chuyển tiếp</strong> hay lời bình của
          người khác.
        </li>
      </ol>
      <textarea
        value={t}
        onChange={(e) => setT(e.target.value)}
        rows={4}
        placeholder={"Tiêu đề bài viết\nĐoạn mở đầu (sapo) của bài"}
        className="mt-2 w-full rounded-md border border-sky-300 bg-white px-3 py-2 text-sm focus:border-stone-900 focus:outline-none"
      />
      <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
        <span className={`text-xs ${ok ? "text-sky-900" : "text-red-700"}`}>
          {n} từ
          {ok ? "" : ` (cần tối thiểu ${L2_MIN_WORDS} từ để chấm cách viết)`}
        </span>
        <button
          type="button"
          disabled={!ok}
          onClick={() => onSubmit(t)}
          className="rounded-md bg-stone-900 px-3 py-1.5 text-xs font-medium text-white disabled:cursor-not-allowed disabled:bg-stone-400"
        >
          Chấm với nội dung đã dán
        </button>
      </div>
      <p className="mt-1 text-[11px] text-sky-900">
        Lớp 1 chấm theo tên miền (không xét tác giả, ngày đăng vì hệ thống không
        đọc được trang); Lớp 2 chấm phần bạn dán.
      </p>
    </div>
  );
}

function weightShares(o) {
  // Tỉ trọng % của từng lớp trong điểm tổng (cộng lại đúng 100%); null khi không tính điểm tổng.
  if (o.score === null) return {};
  const keys = Object.keys(o.applied_weights);
  const pct = roundToTotal(
    keys.map((k) => o.applied_weights[k] * 100),
    100,
  );
  return Object.fromEntries(keys.map((k, i) => [k, pct[i]]));
}

function ScoreBar({ value, levels }) {
  // Thang 0–100 chia 3 vùng màu theo ngưỡng mức (lấy từ backend), có vạch chỉ vị trí điểm.
  const { high, medium } = levels;
  return (
    <div className="mt-3 max-w-md" aria-hidden="true">
      <div className="relative flex h-2 overflow-hidden rounded-full">
        <div className="bg-red-200" style={{ width: `${medium}%` }} />
        <div className="bg-amber-200" style={{ width: `${high - medium}%` }} />
        <div className="flex-1 bg-emerald-200" />
      </div>
      <div className="relative h-3">
        <div
          className="absolute -top-3 h-4 w-0.5 bg-stone-900"
          style={{ left: `calc(${value}% - 1px)` }}
        />
      </div>
      <div className="flex justify-between text-[11px] text-stone-500 tabular-nums">
        <span>0 · Thấp</span>
        <span>{medium} · Trung bình</span>
        <span>{high} · Cao</span>
        <span>100</span>
      </div>
    </div>
  );
}

// Điểm tổng /100 đúng như backend đã dùng để xếp mức.
const final100 = (o) =>
  o.score === null ? null : (o.score_100 ?? to100(o.score));

// Hộp "Chi tiết kỹ thuật" (10/12): bảng nhãn – giá trị, trọng số vẽ thành thanh, luật khóa trần thành nhãn màu.
function TechDetails({ r }) {
  const o = r.overall;
  const [copied, setCopied] = useState(false);
  const weights = Object.entries(o.applied_weights || {});
  const raw100 = o.score_raw == null ? null : to100(o.score_raw);
  const shown = o.score == null ? null : final100(o);
  async function copyId() {
    try {
      await navigator.clipboard.writeText(r.request_id);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  }
  const Row = ({ label, children }) => (
    <div className="grid gap-1 py-2 sm:grid-cols-[10rem_1fr] sm:gap-3">
      <dt className="font-medium text-stone-500">{label}</dt>
      <dd className="text-stone-800">{children}</dd>
    </div>
  );
  return (
    <div className="mt-3 rounded-lg border border-stone-200 bg-stone-50 px-3 py-2 text-xs tabular-nums">
      <div className="flex items-baseline justify-between border-b border-stone-200 pb-2">
        <span className="text-sm font-semibold text-stone-800">
          Chi tiết kỹ thuật
        </span>
        <span className="text-[11px] text-stone-500">
          dành cho người kiểm tra hệ thống
        </span>
      </div>
      <dl className="divide-y divide-stone-200">
        {o.score === null ? (
          <Row label="Điểm tổng">
            Không tính vì chưa đủ bằng chứng (không lớp nào ngoài Cách trình bày
            có kết quả).
          </Row>
        ) : (
          <>
            <Row label="Trọng số áp dụng">
              <ul className="space-y-1">
                {weights.map(([k, v]) => (
                  <li
                    key={k}
                    className="flex items-center gap-2"
                    title={`${fmt(v, 3)} trên thang 0–1`}
                  >
                    <span
                      className={`w-28 shrink-0 ${v > 0 ? "" : "text-stone-400"}`}
                    >
                      {LAYER_SHORT[k]}
                    </span>
                    <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-stone-200">
                      <span
                        className="block h-full rounded-full bg-stone-600"
                        style={{ width: `${v * 100}%` }}
                      />
                    </span>
                    <span
                      className={`w-28 shrink-0 whitespace-nowrap text-right ${v > 0 ? "font-medium" : "text-stone-400"}`}
                    >
                      {v > 0 ? `${fmt(v * 100, 1)}%` : "không có kết quả"}
                    </span>
                  </li>
                ))}
              </ul>
            </Row>
            <Row label="Điểm trước khóa trần">
              <span className="font-semibold">{raw100}/100</span>
              <span className="text-stone-500">
                {" "}
                (thang 0–1: {fmt(o.score_raw, 3)})
              </span>
              {shown !== null && shown !== raw100 && (
                <span className="text-stone-500">
                  {" "}
                  → hiển thị{" "}
                  <span className="font-semibold text-stone-800">
                    {shown}/100
                  </span>
                </span>
              )}
            </Row>
          </>
        )}
        <Row label="Luật khóa trần">
          {o.caps_applied.length ? (
            <span className="flex flex-wrap gap-1.5">
              {o.caps_applied.map((c) => (
                <span
                  key={c}
                  className="rounded-md border border-amber-300 bg-amber-50 px-2 py-0.5 text-amber-900"
                >
                  {CAPS_VI[c] || c}
                </span>
              ))}
            </span>
          ) : (
            <span className="text-stone-500">Không áp dụng</span>
          )}
        </Row>
        <Row label="Thời gian xử lý">
          <span className="flex flex-wrap gap-1.5">
            {[
              ["Tải trang", r.timing_ms.fetch_ms],
              ["Phân tích", r.timing_ms.analysis_ms],
              ["Tổng", r.timing_ms.total_ms],
            ].map(([k, v]) => (
              <span
                key={k}
                className="rounded-md border border-stone-200 bg-white px-2 py-0.5"
              >
                {k} <span className="font-semibold">{v} ms</span>
              </span>
            ))}
          </span>
        </Row>
        <Row label="Mã yêu cầu">
          <span className="flex flex-wrap items-center gap-2">
            <code className="rounded bg-white px-1.5 py-0.5 font-mono text-[11px] text-stone-700 ring-1 ring-stone-200">
              {r.request_id}
            </code>
            <button
              type="button"
              onClick={copyId}
              className="rounded-md border border-stone-300 bg-white px-2 py-0.5 text-[11px] font-medium text-stone-700 hover:bg-stone-100"
            >
              {copied ? "Đã chép" : "Sao chép"}
            </button>
          </span>
        </Row>
      </dl>
    </div>
  );
}

function Breakdown({ r }) {
  // "Cách tính điểm": mỗi lớp đóng góp bao nhiêu điểm (cộng lại đúng điểm trước khóa trần), rồi các luật khóa trần.
  const o = r.overall;
  const keys = Object.keys(r.layers).filter(
    (k) => r.layers[k].status === "scored",
  );
  const shares = weightShares(o);
  const raw100 = to100(o.score_raw);
  const shown = final100(o);
  const pts = roundToTotal(
    keys.map((k) => o.applied_weights[k] * r.layers[k].score * 100),
    raw100,
  );
  return (
    <div className="mt-3 rounded-lg bg-stone-50 px-3 py-2 text-xs text-stone-700">
      <div className="mb-1 font-semibold">Cách tính điểm</div>
      <ul className="space-y-0.5 tabular-nums">
        {keys.map((k, i) => (
          <li key={k}>
            {LAYER_SHORT[k]}: {to100(r.layers[k].score)}/100 × {shares[k]}% ={" "}
            <strong>{pts[i]} điểm</strong>
          </li>
        ))}
        <li className="border-t border-stone-200 pt-0.5">
          Cộng: {raw100} điểm
        </li>
        {o.caps_applied.map((c) => (
          <li key={c} className="font-medium text-amber-800">
            {CAPS_VI[c] || c}
            {shown < raw100 ? (
              <>
                {" "}
                → còn <strong>{shown} điểm</strong>
              </>
            ) : (
              " (điểm đã nằm dưới mức khóa nên giữ nguyên)"
            )}
          </li>
        ))}
      </ul>
      <div className="mt-1 text-[11px] text-stone-500">
        Lớp không có kết quả không được tính; tỉ trọng của các lớp còn lại được
        chia lại cho đủ 100%.
      </div>
    </div>
  );
}

function Result({ r, onPaste }) {
  const o = r.overall;
  const shares = weightShares(o);
  const m = r.extracted_metadata || {};
  const src = r.layers.source;
  const deadLink = src.source_lock_reason === "dead_link";
  const pasted = m.sapo_source === PASTED;
  const askPaste =
    r.input_type === "url" &&
    PASTE_OK.includes(src.fetch_status) &&
    !pasted &&
    !src.source_lock_reason;
  // Không đọc được trang và người dùng chưa dán nội dung: lớp nào lỗi là do thiếu trang, không phải lỗi phần mềm.
  const pageUnread =
    r.input_type === "url" &&
    !!src.fetch_status &&
    src.fetch_status !== "ok" &&
    !pasted;
  const meta = [
    m.title,
    m.domain,
    m.publish_date,
    m.author && `Tác giả: ${m.author}`,
  ].filter(Boolean);
  const shown = final100(o);
  const levels = o.level_thresholds?.high ? o.level_thresholds : DEFAULT_LEVELS;
  return (
    <section className="mt-6 space-y-4">
      {o.contradiction_banner && (
        <div className="rounded-lg border-2 border-red-500 bg-red-50 px-4 py-3 text-sm text-red-900">
          <strong>Cảnh báo mâu thuẫn:</strong> có{" "}
          {r.layers.crosssource.refuting_sources_count} nguồn báo chính thống
          độc lập đưa tin bác bỏ. Xem bài đính chính ở Lớp 4 bên dưới.
        </div>
      )}

      <div className="rounded-xl border border-stone-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-center gap-3">
          <span
            className={`rounded-full px-3 py-1 text-sm font-semibold ${LEVEL_STYLE[o.trust_level]}`}
          >
            {o.trust_label_vi}
          </span>
          {shown !== null && (
            <span
              className={`text-3xl font-semibold tabular-nums ${SCORE_TEXT[o.trust_level]}`}
            >
              {shown}
              <span className="text-base font-normal text-stone-500">/100</span>
            </span>
          )}
          {o.content_unverified && !deadLink && (
            <span className="rounded-full border border-amber-400 bg-amber-50 px-3 py-1 text-xs font-medium text-amber-900">
              {o.unverified_badge_vi}
            </span>
          )}
          {pasted && (
            <span className="rounded-full border border-sky-300 bg-sky-50 px-3 py-1 text-xs font-medium text-sky-900">
              Nội dung do người dùng dán
            </span>
          )}
          {o.override_triggered && (
            <span className="rounded-full border border-red-400 bg-red-50 px-3 py-1 text-xs font-medium text-red-800">
              Khớp nhận định đã bị bác bỏ
            </span>
          )}
          {o.source_lock_triggered && (
            <span className="rounded-full border border-red-400 bg-red-50 px-3 py-1 text-xs font-medium text-red-800">
              {deadLink
                ? "Đường link không tồn tại"
                : "Nguồn đăng tải đáng ngờ"}
            </span>
          )}
        </div>
        {shown !== null && <ScoreBar value={shown} levels={levels} />}
        <p className="mt-3 text-[15px] leading-relaxed text-stone-700">
          <Marked text={o.summary_marked ?? o.summary_explanation} />
        </p>
        {askPaste && <PasteFallback onSubmit={onPaste} />}
        {meta.length > 0 && (
          <p className="mt-3 text-xs text-stone-500">{meta.join(" · ")}</p>
        )}
        {/* 10/12: cách tính điểm gộp vào phần mở rộng, chỉ hiện khi người dùng bấm xem; nút mở trông rõ là bấm được */}
        <details className="group mt-4 rounded-lg border border-stone-300 bg-white">
          <summary className="flex cursor-pointer list-none items-center justify-between gap-2 rounded-lg px-3 py-2 text-sm font-medium text-stone-800 hover:bg-stone-50 [&::-webkit-details-marker]:hidden">
            <span>
              Xem cách tính điểm và chi tiết kỹ thuật
              <span className="ml-1 font-normal text-stone-500 group-open:hidden">
                (bấm để mở)
              </span>
            </span>
            <span
              aria-hidden="true"
              className="text-stone-500 transition-transform group-open:rotate-180"
            >
              ▾
            </span>
          </summary>
          <div className="border-t border-stone-200 px-3 pb-3">
            {o.score !== null && <Breakdown r={r} />}
            <TechDetails r={r} />
          </div>
        </details>
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        {Object.entries(r.layers).map(([k, layer]) => (
          <LayerCard
            key={k}
            name={LAYER_NAME[k]}
            note={LAYER_NOTE[k]}
            layer={layer}
            share={shares[k]}
            pageUnread={pageUnread}
          />
        ))}
      </div>
    </section>
  );
}

function LayerCard({ name, note, layer, share, pageUnread }) {
  const active = layer.status === "scored";
  // Lớp chưa viết (backend trả error "Chưa cài đặt: ...") hiện là "Chưa triển khai" thay vì "Lỗi" khi demo (06/12).
  const notBuilt =
    layer.status === "error" &&
    (layer.reasons[0] || "").startsWith("Chưa cài đặt");
  // Lớp 1/2 không chạy được vì không đọc được trang: không phải lỗi phần mềm, đừng hiện "Lỗi / chưa cài" (10/12).
  const unread = layer.status === "error" && !notBuilt && pageUnread;
  const reasons = notBuilt
    ? ["Thuộc giai đoạn kiểm tra nội dung, chưa có trong bản demo hiện tại"]
    : layer.reasons;
  return (
    <div
      className={`rounded-xl border bg-white p-4 shadow-sm ${active ? "border-stone-200" : "border-dashed border-stone-300"}`}
    >
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold">{name}</h3>
        <span className="text-xs text-stone-500">
          {notBuilt
            ? "Chưa triển khai"
            : unread
              ? "Chưa đọc được trang"
              : STATUS_VI[layer.status]}
        </span>
      </div>
      {note && <p className="text-[11px] text-stone-500">{note}</p>}
      <div className="mt-1 flex items-baseline gap-2">
        {active ? (
          <span
            className={`text-xl font-semibold tabular-nums ${BAND_TEXT[layer.band] || "text-stone-900"}`}
          >
            {to100(layer.score)}
            <span className="text-xs font-normal text-stone-500">/100</span>
          </span>
        ) : (
          <span className="text-xl font-semibold text-stone-400">—</span>
        )}
        {active && share != null && (
          <span className="text-xs text-stone-500">
            chiếm {share}% điểm tổng
          </span>
        )}
        {!active && (
          <span className="text-xs text-stone-500">
            không tính vào điểm tổng
          </span>
        )}
      </div>
      {layer.provenance_matched && (
        <p className="mt-1 text-xs text-sky-800">
          Trùng gần nguyên văn 1 bài báo gốc
          {layer.independent_sources_count < 2
            ? " · chưa có nguồn độc lập thứ 2"
            : ""}
        </p>
      )}
      {layer.independent_sources_count > 0 &&
        !(layer.provenance_matched && layer.independent_sources_count < 2) && (
          <p className="mt-1 text-xs text-stone-600">
            {layer.independent_sources_count} nguồn độc lập ·{" "}
            {layer.supporting_sources_count} xác nhận ·{" "}
            {layer.refuting_sources_count} bác bỏ
          </p>
        )}
      <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-stone-700">
        {reasons.map((x, i) => (
          <li key={i} className={reasonStyle(x)}>
            {x}
          </li>
        ))}
      </ul>
      {layer.evidences.length > 0 && (
        <ul className="mt-3 space-y-2 border-t border-stone-100 pt-2">
          {layer.evidences.map((e, i) => (
            <li key={i} className="text-xs">
              {e.stance && (
                <span
                  className={`mr-1 rounded px-1.5 py-0.5 font-medium ${STANCE_STYLE[e.stance]}`}
                >
                  {STANCE_VI[e.stance] || e.stance}
                </span>
              )}
              {e.verdict && (
                <span className="mr-1 rounded bg-red-100 px-1.5 py-0.5 font-medium text-red-800">
                  {e.verdict}
                </span>
              )}
              {e.url ? (
                <a
                  href={e.url}
                  target="_blank"
                  rel="noreferrer"
                  className="text-stone-900 underline"
                >
                  {e.title || e.url}
                </a>
              ) : (
                <span>{e.title}</span>
              )}
              <span className="text-stone-500">
                {e.source_name ? ` · ${e.source_name}` : ""}
                {e.similarity != null
                  ? ` · tương đồng ${fmt(e.similarity)}`
                  : ""}
                {e.claim_id ? ` · ${e.claim_id}` : ""}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
