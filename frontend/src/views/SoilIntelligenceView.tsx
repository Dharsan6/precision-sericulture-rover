import { useCallback, useEffect, useState } from 'react';
import {
  Bar,
  BarChart,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  AlertTriangle,
  Bug,
  Download,
  FlaskConical,
  History,
  MapPin,
  RefreshCw,
  ShieldAlert,
  Sprout,
} from 'lucide-react';
import { HeatmapCanvas } from '../components/HeatmapCanvas';
import { apiService } from '../services/api';
import type { SpatialGridResponse } from '../types/telemetry';

const API = (import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000').replace(/\/$/, '');

type HistoryCheckpoint = {
  checkpoint_id: string;
  description: string;
  status: string;
  sample_id: string | null;
  source: string | null;
  timestamp: string | null;
  latitude: number;
  longitude: number;
  overall_soil_status: string | null;
  ph: number | null;
  ec: number | null;
  moisture?: number | null;
  temperature?: number | null;
  nitrogen: number | null;
  phosphorus: number | null;
  potassium: number | null;
  soil_health_index?: number | null;
  n_deficiency?: number;
  p_deficiency?: number;
  k_deficiency?: number;
};

type Diagnosis = {
  sample_id: string;
  mission_id: string;
  source: string;
  timestamp: string | null;
  coordinates?: { latitude: number; longitude: number };
  measured: Record<string, number | null>;
  missing_fields?: string[];
  calibrated_npk?: {
    bulk_density_g_cm3: number;
    sample_depth_cm: number;
    conversion_factor: number;
    nitrogen_kg_ha: number;
    phosphorus_kg_ha: number;
    potassium_kg_ha: number;
    status: string;
  } | null;
  soil_health_index?: number | null;
  soil_health_methodology?: string;
  targets: Record<string, number>;
  findings?: string[];
  diagnosis_summary?: {
    overall_condition: string;
    attention_parameters: string[];
    implications: string;
    priority: string;
    next_step: string;
    confidence_note: string;
  };
  amendment_recommendations?: {
    amendment: string;
    condition: string;
    treatment: string;
    quantity: string;
    basis: string;
    validation_status: string;
  }[];
  analysis: {
    ph_status: string;
    ec_status: string;
    overall_soil_status: string;
    n_deficiency: number;
    p_deficiency: number;
    k_deficiency: number;
    soil_health_index: number;
    sericulture_economic_impact: string;
  };
  recommendations: {
    nutrients: { name: string; amount_kg_ha: number }[];
    dosage_basis?: string;
    pesticides: string[];
    pesticide_status: string;
    pesticide_reason: string;
    warning: string;
  };
};

type PestObs = {
  id: number;
  checkpoint_id: string;
  observed_at?: string | null;
  crop_variety?: string | null;
  crop_stage: string;
  symptoms: string;
  suspected_pest: string | null;
  photo_url?: string | null;
  diagnosis_status?: string;
  diagnosis_verified: boolean;
  agronomist_review?: string | null;
  jurisdiction?: string | null;
  label_requirements?: string | null;
  treatment_restrictions?: string | null;
  documented_dosage?: string | null;
  status: string;
};

const fmt = (value: number | null | undefined, digits = 2) =>
  value == null ? 'Not measured' : Number(value).toFixed(digits);

const METRIC_ROWS = [
  { key: 'ph', label: 'Soil pH', unit: '', target: (t: Record<string, number>) => `${fmt(t.ph_min)} – ${fmt(t.ph_max)}` },
  { key: 'ec', label: 'Electrical Conductivity (EC)', unit: 'dS/m', target: (t: Record<string, number>) => `< ${fmt(t.ec_max)}` },
  { key: 'nitrogen', label: 'Nitrogen (N)', unit: 'kg/ha*', target: (t: Record<string, number>) => fmt(t.n) },
  { key: 'phosphorus', label: 'Phosphorus (P)', unit: 'kg/ha*', target: (t: Record<string, number>) => fmt(t.p) },
  { key: 'potassium', label: 'Potassium (K)', unit: 'kg/ha*', target: (t: Record<string, number>) => fmt(t.k) },
  { key: 'moisture', label: 'Soil Moisture', unit: '%', target: () => 'No calibrated target' },
  { key: 'temperature', label: 'Soil Temperature', unit: '°C', target: () => 'No calibrated target' },
  { key: 'organic_carbon', label: 'Organic Carbon', unit: '%', target: () => 'Lab validation required' },
];

export function SoilIntelligenceView() {
  const [missionId, setMissionId] = useState('M001');
  const [mode, setMode] = useState<'SIMULATED' | 'LIVE'>('SIMULATED');
  const [missions, setMissions] = useState<{ mission_id: string; mission_name: string }[]>([]);
  const [history, setHistory] = useState<HistoryCheckpoint[]>([]);
  const [selectedCheckpointId, setSelectedCheckpointId] = useState('');
  const [diagnosis, setDiagnosis] = useState<Diagnosis | null>(null);
  const [pestObs, setPestObs] = useState<PestObs[]>([]);
  const [pestGuidance, setPestGuidance] = useState<{ status: string; reason: string } | null>(null);
  const [spatialModel, setSpatialModel] = useState<'EfficientNet' | 'RandomForest' | 'IDW'>('EfficientNet');
  const [spatialParam, setSpatialParam] = useState<'predicted_n_deficiency' | 'predicted_p_deficiency' | 'predicted_k_deficiency' | 'predicted_ph' | 'predicted_ec'>('predicted_n_deficiency');
  const [spatialData, setSpatialData] = useState<SpatialGridResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [cropStage, setCropStage] = useState('Vegetative');
  const [symptoms, setSymptoms] = useState('');
  const [suspectedPest, setSuspectedPest] = useState('');
  const [pestToken, setPestToken] = useState('');
  const [pestNotice, setPestNotice] = useState('');
  const [bulkDensity, setBulkDensity] = useState('');
  const [sampleDepth, setSampleDepth] = useState('');
  const [compareAId, setCompareAId] = useState('');
  const [compareBId, setCompareBId] = useState('');

  useEffect(() => {
    fetch(API + '/api/missions')
      .then(r => (r.ok ? r.json() : []))
      .then(list => { if (Array.isArray(list)) setMissions(list); })
      .catch(() => setMissions([]));

    fetch(API + '/api/field/pest-guidance')
      .then(r => (r.ok ? r.json() : null))
      .then(g => { if (g) setPestGuidance(g); })
      .catch(() => setPestGuidance(null));
  }, []);

  const loadHistory = useCallback(async () => {
    setLoading(true);
    try {
      const [histRes, pestRes] = await Promise.all([
        fetch(`${API}/api/field/history?mission_id=${encodeURIComponent(missionId)}&mode=${mode}`),
        fetch(`${API}/api/field/pest-observations?mission_id=${encodeURIComponent(missionId)}`),
      ]);
      if (!histRes.ok) throw new Error(`History API returned ${histRes.status}`);
      const histJson = await histRes.json() as { checkpoints: HistoryCheckpoint[] };
      setHistory(histJson.checkpoints || []);
      if (pestRes.ok) {
        setPestObs(await pestRes.json());
      }
      setError('');
    } catch (e) {
      setError('Unable to load Soil Intelligence data: ' + String(e));
    } finally {
      setLoading(false);
    }
  }, [missionId, mode]);

  useEffect(() => {
    const timer = setTimeout(() => { void loadHistory(); }, 0);
    return () => clearTimeout(timer);
  }, [loadHistory]);

  const effectiveCheckpointId =
    selectedCheckpointId || history.find(h => h.sample_id)?.checkpoint_id || history[0]?.checkpoint_id || '';
  const selected = history.find(h => h.checkpoint_id === effectiveCheckpointId) || null;
  const activeDiagnosis = selected?.sample_id && diagnosis?.sample_id === selected.sample_id ? diagnosis : null;

  useEffect(() => {
    const sampleId = selected?.sample_id;
    if (!sampleId) return;
    let active = true;
    const params = new URLSearchParams();
    const bd = Number(bulkDensity);
    const sd = Number(sampleDepth);
    if (bulkDensity && sampleDepth && bd >= 0.8 && bd <= 2.2 && sd >= 5 && sd <= 50) {
      params.set('bulk_density_g_cm3', String(bd));
      params.set('sample_depth_cm', String(sd));
    }
    const qs = params.toString();
    fetch(`${API}/api/field/checkpoints/${encodeURIComponent(sampleId)}${qs ? `?${qs}` : ''}`)
      .then(r => { if (!r.ok) throw new Error('Diagnosis unavailable'); return r.json(); })
      .then(d => { if (active) setDiagnosis(d as Diagnosis); })
      .catch(e => { if (active) setError(String(e)); });
    return () => { active = false; };
  }, [selected?.sample_id, bulkDensity, sampleDepth]);

  useEffect(() => {
    let active = true;
    apiService.getSpatialPredictions(spatialModel)
      .then(res => { if (active) setSpatialData(res); })
      .catch(() => { if (active) setSpatialData(null); });
    return () => { active = false; };
  }, [spatialModel]);

  const sampledCount = history.filter(h => h.status === 'SAMPLED').length;
  const deficientCount = history.filter(h => h.overall_soil_status && h.overall_soil_status !== 'SUFFICIENT').length;

  const submitPestObservation = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!effectiveCheckpointId || !symptoms.trim()) return;
    setPestNotice('');
    try {
      const res = await fetch(`${API}/api/field/pest-observations`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(pestToken ? { 'X-Rover-Token': pestToken } : {}),
        },
        body: JSON.stringify({
          mission_id: missionId,
          checkpoint_id: effectiveCheckpointId,
          crop_stage: cropStage,
          symptoms: symptoms.trim(),
          suspected_pest: suspectedPest.trim() || null,
        }),
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        throw new Error(errBody.detail || `HTTP ${res.status}`);
      }
      setSymptoms('');
      setSuspectedPest('');
      setPestNotice('Pest observation logged (AWAITING_EXPERT_DIAGNOSIS). No pesticide dose prescribed.');
      await loadHistory();
    } catch (err) {
      setPestNotice('Submit failed: ' + (err instanceof Error ? err.message : String(err)));
    }
  };

  const npkChartData = activeDiagnosis ? [
    { nutrient: 'Nitrogen (N)', Measured: activeDiagnosis.measured.nitrogen ?? 0, Target: activeDiagnosis.targets.n },
    { nutrient: 'Phosphorus (P)', Measured: activeDiagnosis.measured.phosphorus ?? 0, Target: activeDiagnosis.targets.p },
    { nutrient: 'Potassium (K)', Measured: activeDiagnosis.measured.potassium ?? 0, Target: activeDiagnosis.targets.k },
  ] : [];

  const sampledHistory = history.filter(h => h.status === 'SAMPLED');
  const effCompareA = compareAId || sampledHistory[0]?.checkpoint_id || '';
  const effCompareB = compareBId || sampledHistory[Math.min(4, Math.max(0, sampledHistory.length - 1))]?.checkpoint_id || '';
  const cpA = sampledHistory.find(h => h.checkpoint_id === effCompareA) || null;
  const cpB = sampledHistory.find(h => h.checkpoint_id === effCompareB) || null;
  const compareChartData = cpA && cpB ? [
    { metric: 'N', [cpA.checkpoint_id]: cpA.nitrogen ?? 0, [cpB.checkpoint_id]: cpB.nitrogen ?? 0 },
    { metric: 'P', [cpA.checkpoint_id]: cpA.phosphorus ?? 0, [cpB.checkpoint_id]: cpB.phosphorus ?? 0 },
    { metric: 'K', [cpA.checkpoint_id]: cpA.potassium ?? 0, [cpB.checkpoint_id]: cpB.potassium ?? 0 },
    { metric: 'Moisture %', [cpA.checkpoint_id]: cpA.moisture ?? 0, [cpB.checkpoint_id]: cpB.moisture ?? 0 },
    { metric: 'Health', [cpA.checkpoint_id]: cpA.soil_health_index ?? 0, [cpB.checkpoint_id]: cpB.soil_health_index ?? 0 },
  ] : [];

  return (
    <div className="space-y-6 pb-12">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-2xl font-black flex items-center gap-2">
            <FlaskConical className="text-sky-400" /> Soil Intelligence & Diagnosis
          </h2>
          <p className="text-sm text-slate-400 mt-1">
            Per-checkpoint measured vs. mulberry targets, nutrient deficiency audit, ML spatial predictions, and diagnosis history.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={() => setMode('SIMULATED')}
            className={`px-3 py-2 rounded-lg border text-xs font-semibold ${mode === 'SIMULATED' ? 'border-emerald-500 text-emerald-300 bg-emerald-500/10' : 'border-slate-700 text-slate-300'}`}
          >
            Simulated
          </button>
          <button
            onClick={() => setMode('LIVE')}
            className={`px-3 py-2 rounded-lg border text-xs font-semibold ${mode === 'LIVE' ? 'border-emerald-500 text-emerald-300 bg-emerald-500/10' : 'border-slate-700 text-slate-300'}`}
          >
            Live GPS Reports
          </button>
          <a
            href={`${API}/api/field/report.csv?mission_id=${encodeURIComponent(missionId)}&mode=${mode}`}
            className="flex items-center gap-1.5 rounded-lg border border-sky-700 px-3 py-2 text-xs font-semibold text-sky-300 hover:bg-sky-900/40"
          >
            <Download size={14} /> Export CSV Report
          </a>
          <button
            title="Refresh"
            onClick={() => void loadHistory()}
            className="rounded-lg border border-slate-700 p-2 text-slate-300 hover:bg-slate-800"
          >
            <RefreshCw size={16} />
          </button>
        </div>
      </div>

      {/* Mission & Checkpoint Selector Bar */}
      <div className="bg-slate-900 border border-slate-800 rounded-2xl p-4 flex flex-wrap items-center gap-4">
        <label className="text-xs text-slate-300 flex items-center gap-2">
          Mission
          <select
            value={missionId}
            onChange={e => { setMissionId(e.target.value); setSelectedCheckpointId(''); }}
            className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-slate-100"
          >
            {!missions.some(m => m.mission_id === missionId) && <option value={missionId}>{missionId}</option>}
            {missions.map(m => (
              <option key={m.mission_id} value={m.mission_id}>{m.mission_name || m.mission_id}</option>
            ))}
          </select>
        </label>

        <label className="text-xs text-slate-300 flex items-center gap-2">
          Checkpoint
          <select
            value={effectiveCheckpointId}
            onChange={e => setSelectedCheckpointId(e.target.value)}
            className="bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-slate-100 min-w-[210px]"
          >
            {history.length === 0 && <option value="">No checkpoints recorded</option>}
            {history.map(cp => (
              <option key={cp.checkpoint_id} value={cp.checkpoint_id}>
                {cp.checkpoint_id} — {cp.status} {cp.sample_id ? `(${cp.sample_id})` : ''}
              </option>
            ))}
          </select>
        </label>

        <div className="ml-auto flex flex-wrap gap-2 text-xs">
          <span className="px-2.5 py-1 rounded bg-slate-800 text-slate-200">{sampledCount}/{history.length} sampled</span>
          <span className="px-2.5 py-1 rounded bg-amber-500/10 border border-amber-500/30 text-amber-300">{deficientCount} deficient</span>
        </div>
      </div>

      {error && (
        <div className="text-sm border border-rose-500/40 bg-rose-500/10 text-rose-300 rounded-xl p-3 flex items-center gap-2">
          <AlertTriangle size={18} /> {error}
        </div>
      )}

      {loading && history.length === 0 && (
        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-8 text-center text-sm text-slate-400">
          Loading Soil Intelligence telemetry...
        </div>
      )}

      {!loading && history.length === 0 && (
        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-8 text-center text-sm text-slate-400">
          No checkpoints or soil observations found for mission <span className="font-mono text-slate-200">{missionId}</span> in {mode} mode.
        </div>
      )}

      {selected && !selected.sample_id && (
        <div className="bg-slate-900 border border-amber-500/30 rounded-2xl p-5 text-sm text-amber-300">
          Checkpoint <span className="font-bold">{selected.checkpoint_id}</span> is currently <span className="font-mono">PENDING</span>. No mock soil measurements will be substituted.
        </div>
      )}

      {activeDiagnosis && selected?.sample_id === activeDiagnosis.sample_id && (
        <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
          {/* Measured vs Target Table */}
          <section className="xl:col-span-2 bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="font-bold text-lg">Measured vs. Mulberry Targets — {selected.checkpoint_id}</h3>
              <div className="flex flex-wrap gap-2 text-xs">
                <span className="px-2 py-1 rounded bg-slate-800 font-mono">{activeDiagnosis.sample_id}</span>
                <span className="px-2 py-1 rounded bg-sky-500/10 border border-sky-500/30 text-sky-300">{activeDiagnosis.source}</span>
                {activeDiagnosis.timestamp && (
                  <span className="px-2 py-1 rounded bg-slate-800 text-slate-300">{new Date(activeDiagnosis.timestamp).toLocaleString()}</span>
                )}
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-sm text-left">
                <thead className="text-slate-400 border-b border-slate-700 text-xs uppercase">
                  <tr>
                    <th className="py-2.5">Parameter</th>
                    <th>Measured</th>
                    <th>Configured Target</th>
                    <th>Status</th>
                    <th>Explanation</th>
                  </tr>
                </thead>
                <tbody>
                  {METRIC_ROWS.map(row => {
                    const val = activeDiagnosis.measured[row.key];
                    let badge = 'RECORDED';
                    let explanation = val == null ? 'Not measured by probe; no mock value substituted.' : 'Recorded telemetry value.';
                    if (val == null) badge = 'NOT MEASURED';
                    else if (row.key === 'ph') {
                      badge = activeDiagnosis.analysis.ph_status;
                      explanation = badge === 'OPTIMAL'
                        ? 'Within optimal Morus alba pH range (6.5–7.5).'
                        : badge === 'LOW'
                          ? 'Acidic soil; consult lab buffer test before lime dosing.'
                          : 'Alkaline soil; consult lab salinity/ESP test before gypsum.';
                    } else if (row.key === 'ec') {
                      badge = activeDiagnosis.analysis.ec_status;
                      explanation = badge === 'HIGH' ? 'Elevated salinity (>= 1.0 dS/m) may stress mulberry roots.' : 'Normal electrical conductivity for mulberry.';
                    } else if (row.key === 'nitrogen') {
                      badge = activeDiagnosis.analysis.n_deficiency > 0 ? `DEFICIT (${activeDiagnosis.analysis.n_deficiency.toFixed(1)})` : 'SUFFICIENT';
                      explanation = activeDiagnosis.analysis.n_deficiency > 0 ? `Shortfall of ${activeDiagnosis.analysis.n_deficiency.toFixed(1)} vs target (raw mg/kg unless calibrated).` : 'Meets configured N target.';
                    } else if (row.key === 'phosphorus') {
                      badge = activeDiagnosis.analysis.p_deficiency > 0 ? `DEFICIT (${activeDiagnosis.analysis.p_deficiency.toFixed(1)})` : 'SUFFICIENT';
                      explanation = activeDiagnosis.analysis.p_deficiency > 0 ? `Shortfall of ${activeDiagnosis.analysis.p_deficiency.toFixed(1)}; SSP uses P->P2O5 x2.291.` : 'Meets configured P target.';
                    } else if (row.key === 'potassium') {
                      badge = activeDiagnosis.analysis.k_deficiency > 0 ? `DEFICIT (${activeDiagnosis.analysis.k_deficiency.toFixed(1)})` : 'SUFFICIENT';
                      explanation = activeDiagnosis.analysis.k_deficiency > 0 ? `Shortfall of ${activeDiagnosis.analysis.k_deficiency.toFixed(1)}; MOP uses K->K2O x1.205.` : 'Meets configured K target.';
                    } else if (row.key === 'moisture') {
                      explanation = 'Volumetric/sensor moisture; no fixed universal target configured.';
                    } else if (row.key === 'temperature') {
                      explanation = 'Soil root-zone temperature; monitor extremes.';
                    } else if (row.key === 'organic_carbon') {
                      explanation = 'Requires laboratory soil organic carbon verification.';
                    }
                    return (
                      <tr key={row.key} className="border-b border-slate-800/80">
                        <td className="py-2.5 font-medium text-slate-200">{row.label}</td>
                        <td className="font-mono text-slate-100">{val == null ? 'Not measured' : `${fmt(val)} ${row.unit}`}</td>
                        <td className="text-slate-400">{row.target(activeDiagnosis.targets)} {val != null && row.target(activeDiagnosis.targets) !== 'No calibrated target' && row.target(activeDiagnosis.targets) !== 'Lab validation required' ? row.unit : ''}</td>
                        <td>
                          <span className={`text-xs px-2 py-0.5 rounded font-semibold ${
                            badge === 'NOT MEASURED' ? 'bg-slate-800 text-slate-400'
                              : badge.includes('LOW') || badge.includes('HIGH') || badge.includes('DEFICIT')
                                ? 'bg-amber-500/15 text-amber-300'
                                : 'bg-emerald-500/15 text-emerald-300'
                          }`}>
                            {badge}
                          </span>
                        </td>
                        <td className="text-xs text-slate-400">{explanation}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {activeDiagnosis.findings && activeDiagnosis.findings.length > 0 && (
              <div className="bg-slate-950/60 border border-slate-800 rounded-xl p-3.5 space-y-1.5">
                <h4 className="text-xs font-bold uppercase tracking-wider text-slate-400">Diagnostic Findings</h4>
                <ul className="text-xs text-slate-300 space-y-1 list-disc list-inside">
                  {activeDiagnosis.findings.map((f, i) => <li key={i}>{f}</li>)}
                </ul>
              </div>
            )}

            {npkChartData.length > 0 && (
              <div className="bg-slate-950/60 border border-slate-800 rounded-xl p-3.5">
                <h4 className="text-xs font-bold uppercase tracking-wider text-slate-400 mb-2">Measured vs. Configured Target NPK</h4>
                <div className="h-44 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={npkChartData}>
                      <XAxis dataKey="nutrient" stroke="#94a3b8" fontSize={11} />
                      <YAxis stroke="#94a3b8" fontSize={11} />
                      <Tooltip contentStyle={{ backgroundColor: '#0f172a', borderColor: '#334155', fontSize: 12 }} />
                      <Legend wrapperStyle={{ fontSize: 11 }} />
                      <Bar dataKey="Measured" fill="#10b981" radius={[4, 4, 0, 0]} />
                      <Bar dataKey="Target" fill="#38bdf8" radius={[4, 4, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>
            )}
          </section>

          {/* Soil Health & Nutrient Deficiency Summary */}
          <section className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-4">
            <h3 className="font-bold text-lg flex items-center gap-2">
              <Sprout className="text-emerald-400" size={18} /> Soil Health & Amendments
            </h3>
            <div className="grid grid-cols-2 gap-3 text-xs">
              <div className="bg-slate-950 border border-slate-800 rounded-xl p-3">
                <p className="text-slate-400">Overall Status</p>
                <p className="text-sm font-bold text-emerald-300 mt-1">{activeDiagnosis.analysis.overall_soil_status}</p>
              </div>
              <div className="bg-slate-950 border border-slate-800 rounded-xl p-3">
                <p className="text-slate-400">Soil Health Index</p>
                <p className="text-sm font-bold text-sky-300 mt-1">
                  {selected.soil_health_index != null ? `${selected.soil_health_index.toFixed(1)} / 100` : 'Not measured'}
                </p>
              </div>
            </div>
            {activeDiagnosis.soil_health_methodology && (
              <p className="text-[11px] text-slate-400 bg-slate-950/60 border border-slate-800 rounded-lg p-2.5">
                {activeDiagnosis.soil_health_methodology}
              </p>
            )}

            {/* pH & EC Status Visualizations */}
            <div className="space-y-2 text-xs bg-slate-950/60 border border-slate-800 rounded-xl p-3">
              <div>
                <div className="flex justify-between mb-1">
                  <span className="text-slate-400">pH ({fmt(activeDiagnosis.measured.ph)}) · Target 6.5–7.5</span>
                  <span className="text-emerald-300 font-semibold">{activeDiagnosis.analysis.ph_status}</span>
                </div>
                <div className="w-full h-2 bg-slate-800 rounded-full overflow-hidden">
                  <div
                    className={`h-2 ${activeDiagnosis.analysis.ph_status === 'OPTIMAL' ? 'bg-emerald-500' : 'bg-amber-500'}`}
                    style={{ width: `${Math.min(100, Math.max(5, ((activeDiagnosis.measured.ph ?? 7) / 14) * 100))}%` }}
                  />
                </div>
              </div>
              <div>
                <div className="flex justify-between mb-1">
                  <span className="text-slate-400">EC ({fmt(activeDiagnosis.measured.ec)} dS/m) · Target &lt; 1.0</span>
                  <span className="text-sky-300 font-semibold">{activeDiagnosis.analysis.ec_status}</span>
                </div>
                <div className="w-full h-2 bg-slate-800 rounded-full overflow-hidden">
                  <div
                    className={`h-2 ${activeDiagnosis.analysis.ec_status === 'NORMAL' ? 'bg-sky-500' : 'bg-rose-500'}`}
                    style={{ width: `${Math.min(100, Math.max(5, ((activeDiagnosis.measured.ec ?? 0) / 2.5) * 100))}%` }}
                  />
                </div>
              </div>
            </div>

            {/* Optional Lab Calibration Inputs */}
            <div className="bg-slate-950/60 border border-slate-800 rounded-xl p-3 space-y-2 text-xs">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-slate-300">Optional Lab Calibration (mg/kg → kg/ha)</span>
                <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-sky-300">
                  {activeDiagnosis.recommendations.dosage_basis || 'UNCALIBRATED_RESEARCH_ESTIMATE'}
                </span>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <input
                  type="number"
                  step="0.05"
                  min="0.8"
                  max="2.2"
                  value={bulkDensity}
                  onChange={e => setBulkDensity(e.target.value)}
                  placeholder="Bulk density (0.8–2.2 g/cm³)"
                  className="bg-slate-900 border border-slate-700 rounded px-2 py-1 text-slate-200"
                />
                <input
                  type="number"
                  step="1"
                  min="5"
                  max="50"
                  value={sampleDepth}
                  onChange={e => setSampleDepth(e.target.value)}
                  placeholder="Depth (5–50 cm)"
                  className="bg-slate-900 border border-slate-700 rounded px-2 py-1 text-slate-200"
                />
              </div>
              {activeDiagnosis.calibrated_npk && (
                <p className="text-[11px] text-emerald-300 font-mono">
                  Factor {activeDiagnosis.calibrated_npk.conversion_factor} → N={activeDiagnosis.calibrated_npk.nitrogen_kg_ha}, P={activeDiagnosis.calibrated_npk.phosphorus_kg_ha}, K={activeDiagnosis.calibrated_npk.potassium_kg_ha} kg/ha
                </p>
              )}
            </div>

            <div className="space-y-2">
              <p className="text-xs font-semibold text-slate-400 uppercase">Indicative Nutrient Estimates</p>
              {activeDiagnosis.recommendations.nutrients.map(n => (
                <div key={n.name} className="flex justify-between items-center bg-slate-800/60 border border-slate-700/60 rounded-lg px-3 py-2 text-sm">
                  <span className="text-slate-300">{n.name}</span>
                  <span className="font-mono font-bold text-white">{fmt(n.amount_kg_ha, 1)} kg/ha*</span>
                </div>
              ))}
              <p className="text-[11px] text-amber-300 leading-relaxed">{activeDiagnosis.recommendations.warning}</p>
            </div>
          </section>
        </div>
      )}

      {activeDiagnosis?.amendment_recommendations && (
        <section className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-3">
          <h3 className="font-bold text-lg flex items-center gap-2">
            <Sprout className="text-emerald-400" size={18} /> Site-Specific Nutrient & Amendment Recommendations — {selected?.checkpoint_id}
          </h3>
          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left">
              <thead className="text-slate-400 border-b border-slate-700 uppercase">
                <tr>
                  <th className="py-2">Nutrient / Amendment</th>
                  <th>Observed Condition</th>
                  <th>Possible Treatment</th>
                  <th>Estimated Quantity</th>
                  <th>Evidence & Calculation Basis</th>
                  <th>Validation Status</th>
                </tr>
              </thead>
              <tbody>
                {activeDiagnosis.amendment_recommendations.map(row => (
                  <tr key={row.amendment} className="border-b border-slate-800/80">
                    <td className="py-2.5 font-semibold text-slate-200">{row.amendment}</td>
                    <td className="text-slate-300">{row.condition}</td>
                    <td className="text-slate-300">{row.treatment}</td>
                    <td className="font-mono text-emerald-300">{row.quantity}</td>
                    <td className="text-slate-400">{row.basis}</td>
                    <td>
                      <span className="px-2 py-0.5 rounded bg-slate-800 text-amber-300 font-semibold">
                        {row.validation_status}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {sampledHistory.length >= 2 && cpA && cpB && (
        <section className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h3 className="font-bold text-lg">Compare Checkpoints</h3>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <select value={effCompareA} onChange={e => setCompareAId(e.target.value)} className="bg-slate-950 border border-slate-700 rounded px-2 py-1 text-slate-200">
                {sampledHistory.map(h => <option key={h.checkpoint_id} value={h.checkpoint_id}>{h.checkpoint_id} ({h.sample_id})</option>)}
              </select>
              <span className="text-slate-400">vs</span>
              <select value={effCompareB} onChange={e => setCompareBId(e.target.value)} className="bg-slate-950 border border-slate-700 rounded px-2 py-1 text-slate-200">
                {sampledHistory.map(h => <option key={h.checkpoint_id} value={h.checkpoint_id}>{h.checkpoint_id} ({h.sample_id})</option>)}
              </select>
            </div>
          </div>
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="h-56 bg-slate-950/60 border border-slate-800 rounded-xl p-3">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={compareChartData}>
                  <XAxis dataKey="metric" stroke="#94a3b8" fontSize={11} />
                  <YAxis stroke="#94a3b8" fontSize={11} />
                  <Tooltip contentStyle={{ backgroundColor: '#0f172a', borderColor: '#334155', fontSize: 12 }} />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  <Bar dataKey={cpA.checkpoint_id} fill="#10b981" radius={[4, 4, 0, 0]} />
                  <Bar dataKey={cpB.checkpoint_id} fill="#38bdf8" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
            <div className="overflow-x-auto bg-slate-950/60 border border-slate-800 rounded-xl p-3">
              <table className="w-full text-xs text-left">
                <thead className="text-slate-400 border-b border-slate-700">
                  <tr><th className="py-2">Parameter</th><th>{cpA.checkpoint_id}</th><th>{cpB.checkpoint_id}</th></tr>
                </thead>
                <tbody>
                  <tr className="border-b border-slate-800"><td className="py-2">pH</td><td className="font-mono">{fmt(cpA.ph)}</td><td className="font-mono">{fmt(cpB.ph)}</td></tr>
                  <tr className="border-b border-slate-800"><td className="py-2">EC (dS/m)</td><td className="font-mono">{fmt(cpA.ec)}</td><td className="font-mono">{fmt(cpB.ec)}</td></tr>
                  <tr className="border-b border-slate-800"><td className="py-2">Moisture (%)</td><td className="font-mono">{fmt(cpA.moisture)}</td><td className="font-mono">{fmt(cpB.moisture)}</td></tr>
                  <tr className="border-b border-slate-800"><td className="py-2">N / P / K</td><td className="font-mono">{`${Math.round(cpA.nitrogen ?? 0)} / ${Math.round(cpA.phosphorus ?? 0)} / ${Math.round(cpA.potassium ?? 0)}`}</td><td className="font-mono">{`${Math.round(cpB.nitrogen ?? 0)} / ${Math.round(cpB.phosphorus ?? 0)} / ${Math.round(cpB.potassium ?? 0)}`}</td></tr>
                  <tr><td className="py-2">Soil Status</td><td className="text-emerald-300 font-semibold">{cpA.overall_soil_status || '—'}</td><td className="text-sky-300 font-semibold">{cpB.overall_soil_status || '—'}</td></tr>
                </tbody>
              </table>
            </div>
          </div>
        </section>
      )}

      {/* Spatial ML Soil Map & Pest Guidance */}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
        <section className="xl:col-span-2 bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h3 className="font-bold text-lg flex items-center gap-2">
              <MapPin className="text-emerald-400" size={18} /> Spatial Soil Maps & ML Predictions
            </h3>
            <div className="flex flex-wrap gap-2 text-xs">
              {(['EfficientNet', 'RandomForest', 'IDW'] as const).map(m => (
                <button
                  key={m}
                  onClick={() => setSpatialModel(m)}
                  className={`px-2.5 py-1 rounded-lg border font-mono ${spatialModel === m ? 'border-emerald-500 bg-emerald-500/15 text-emerald-300' : 'border-slate-700 text-slate-400'}`}
                >
                  {m === 'EfficientNet' ? 'PyTorch Spatial MLP' : m}
                </button>
              ))}
              <select
                value={spatialParam}
                onChange={e => setSpatialParam(e.target.value as typeof spatialParam)}
                className="bg-slate-950 border border-slate-700 rounded-lg px-2 py-1 text-slate-200"
              >
                <option value="predicted_n_deficiency">N Deficiency</option>
                <option value="predicted_p_deficiency">P Deficiency</option>
                <option value="predicted_k_deficiency">K Deficiency</option>
                <option value="predicted_ph">Predicted pH</option>
                <option value="predicted_ec">Predicted EC</option>
              </select>
            </div>
          </div>
          {spatialData ? (
            <HeatmapCanvas
              predictions={spatialData.predictions}
              parameter={spatialParam}
              modelType={spatialModel}
            />
          ) : (
            <p className="text-sm text-slate-400">Spatial ML prediction grid unavailable.</p>
          )}
        </section>

        <section className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-4">
          <h3 className="font-bold text-lg flex items-center gap-2">
            <Bug className="text-amber-400" size={18} /> Pest Observation & Guidance
          </h3>
          <div className="bg-slate-950 border border-amber-500/30 rounded-xl p-3 text-xs space-y-1.5">
            <p className="font-semibold text-amber-300 flex items-center gap-1.5">
              <ShieldAlert size={14} /> Unable to recommend pesticide quantity without a verified pest or disease diagnosis.
            </p>
            <p className="text-slate-400">
              {pestGuidance?.reason || 'Soil pH, EC and NPK cannot identify pests or prescribe safe pesticide rates.'}
            </p>
          </div>
          <div className="space-y-2 max-h-48 overflow-y-auto">
            {pestObs.length === 0 ? (
              <p className="text-xs text-slate-400">No pest observations logged for mission {missionId}.</p>
            ) : (
              pestObs.map(obs => (
                <div key={obs.id} className="bg-slate-800/60 border border-slate-700 rounded-lg p-3 text-xs space-y-1">
                  <div className="flex justify-between gap-2">
                    <span className="font-bold text-slate-200">
                      {obs.checkpoint_id} · {obs.crop_variety || 'Morus alba'} ({obs.crop_stage})
                    </span>
                    <span className={obs.diagnosis_verified ? 'text-emerald-300 font-semibold' : 'text-amber-300 font-semibold'}>
                      {obs.diagnosis_status || obs.status}
                    </span>
                  </div>
                  <p className="text-slate-300">{obs.symptoms}</p>
                  {obs.suspected_pest && <p className="text-slate-400">Suspected: {obs.suspected_pest}</p>}
                  {obs.agronomist_review && <p className="text-emerald-300">Review: {obs.agronomist_review}</p>}
                  {obs.documented_dosage && <p className="text-emerald-200 font-mono">Documented dosage: {obs.documented_dosage}</p>}
                  {(obs.jurisdiction || obs.label_requirements || obs.treatment_restrictions) && (
                    <p className="text-[11px] text-sky-300">
                      {[obs.jurisdiction, obs.label_requirements, obs.treatment_restrictions].filter(Boolean).join(' · ')}
                    </p>
                  )}
                </div>
              ))
            )}
          </div>
          <form onSubmit={submitPestObservation} className="border-t border-slate-800 pt-3 space-y-2 text-xs">
            <p className="font-semibold text-slate-300">Log Checkpoint Pest Observation (Authenticated)</p>
            <div className="grid grid-cols-2 gap-2">
              <input
                value={cropStage}
                onChange={e => setCropStage(e.target.value)}
                placeholder="Crop stage"
                className="bg-slate-950 border border-slate-700 rounded px-2 py-1.5 text-slate-200"
              />
              <input
                value={suspectedPest}
                onChange={e => setSuspectedPest(e.target.value)}
                placeholder="Suspected pest (optional)"
                className="bg-slate-950 border border-slate-700 rounded px-2 py-1.5 text-slate-200"
              />
            </div>
            <input
              value={symptoms}
              onChange={e => setSymptoms(e.target.value)}
              placeholder="Observed leaf/stem symptoms..."
              className="w-full bg-slate-950 border border-slate-700 rounded px-2 py-1.5 text-slate-200"
            />
            <div className="flex gap-2">
              <input
                type="password"
                value={pestToken}
                onChange={e => setPestToken(e.target.value)}
                placeholder="X-Rover-Token"
                className="flex-1 bg-slate-950 border border-slate-700 rounded px-2 py-1.5 text-slate-200"
              />
              <button
                type="submit"
                disabled={!symptoms.trim() || !effectiveCheckpointId}
                className="px-3 py-1.5 rounded bg-amber-500 hover:bg-amber-400 disabled:opacity-50 text-slate-950 font-bold"
              >
                Log Observation
              </button>
            </div>
            {pestNotice && <p className="text-[11px] text-sky-300">{pestNotice}</p>}
          </form>
        </section>
      </div>

      {/* Checkpoint Diagnosis History Table */}
      <section className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-3">
        <h3 className="font-bold text-lg flex items-center gap-2">
          <History className="text-sky-400" size={18} /> Checkpoint Diagnosis History
        </h3>
        <div className="overflow-x-auto">
          <table className="w-full text-xs text-left">
            <thead className="text-slate-400 border-b border-slate-700 uppercase">
              <tr>
                <th className="py-2">Checkpoint</th>
                <th>Status</th>
                <th>Sample ID</th>
                <th>Source</th>
                <th>pH</th>
                <th>EC</th>
                <th>N / P / K</th>
                <th>Diagnosis</th>
                <th>Timestamp</th>
              </tr>
            </thead>
            <tbody>
              {history.map(h => (
                <tr
                  key={h.checkpoint_id}
                  onClick={() => setSelectedCheckpointId(h.checkpoint_id)}
                  className={`border-b border-slate-800 cursor-pointer hover:bg-slate-800/50 ${
                    h.checkpoint_id === effectiveCheckpointId ? 'bg-emerald-500/10' : ''
                  }`}
                >
                  <td className="py-2.5 font-bold text-slate-200">{h.checkpoint_id}</td>
                  <td className={h.status === 'SAMPLED' ? 'text-emerald-300' : 'text-amber-300'}>{h.status}</td>
                  <td className="font-mono text-slate-300">{h.sample_id || '—'}</td>
                  <td className="text-slate-400">{h.source || '—'}</td>
                  <td className="font-mono">{fmt(h.ph)}</td>
                  <td className="font-mono">{fmt(h.ec)}</td>
                  <td className="font-mono">{h.nitrogen != null ? `${Math.round(h.nitrogen)} / ${Math.round(h.phosphorus ?? 0)} / ${Math.round(h.potassium ?? 0)}` : '—'}</td>
                  <td className="font-semibold">{h.overall_soil_status || '—'}</td>
                  <td className="text-slate-400">{h.timestamp ? new Date(h.timestamp).toLocaleString() : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
