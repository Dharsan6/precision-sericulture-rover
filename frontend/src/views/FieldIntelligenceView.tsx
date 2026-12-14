import { useCallback, useEffect, useRef, useState } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import { AlertTriangle, Bot, CircleStop, FlaskConical, MapPinned, Play, RefreshCw, Sprout } from 'lucide-react';

type Point = { latitude: number; longitude: number };
type Checkpoint = Point & { id: string; sequence?: number; description: string; sample_id: string | null; timestamp?: string | null; source: string | null; status: string };
type Observation = Point & { sample_id: string; source: string; ph: number; ec: number };
type FieldOverview = {
  mission_id: string; mode: 'SIMULATED' | 'LIVE'; connection: string;
  rover: (Point & {
    source: string;
    rover_state: string;
    battery_soc: number | null;
    heading_deg?: number;
    speed_mps?: number;
    gps_fix?: string;
    horizontal_accuracy_m?: number | null;
    timestamp?: string | null;
    last_seen_age_s?: number;
  }) | null;
  track: Point[]; waypoints: Checkpoint[]; observations: Observation[];
  summary: { sample_count: number; checkpoints_completed: number; checkpoints_total: number; progress_pct?: number };
};
type Diagnosis = {
  sample_id: string; source: string; timestamp: string | null;
  coordinates?: { latitude: number; longitude: number };
  measured: Record<string, number | null>;
  missing_fields?: string[];
  targets: Record<string, number>;
  findings?: string[];
  analysis: { ph_status: string; ec_status: string; overall_soil_status: string; n_deficiency: number; p_deficiency: number; k_deficiency: number };
  recommendations: {
    nutrients: { name: string; amount_kg_ha: number }[];
    pesticide_status: string; pesticide_reason: string; warning: string;
  };
};

const API = (import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000').replace(/\/$/, '');
const fmt = (value: number | null | undefined) => value == null ? 'Not measured' : Number(value).toFixed(2);
const metrics = [
  { id: 'ph', label: 'pH', unit: '', target: (t: Record<string, number>) => fmt(t.ph_min) + '–' + fmt(t.ph_max) },
  { id: 'ec', label: 'EC', unit: 'dS/m', target: (t: Record<string, number>) => '< ' + fmt(t.ec_max) },
  { id: 'nitrogen', label: 'Nitrogen', unit: 'kg/ha*', target: (t: Record<string, number>) => fmt(t.n) },
  { id: 'phosphorus', label: 'Phosphorus', unit: 'kg/ha*', target: (t: Record<string, number>) => fmt(t.p) },
  { id: 'potassium', label: 'Potassium', unit: 'kg/ha*', target: (t: Record<string, number>) => fmt(t.k) },
  { id: 'moisture', label: 'Moisture', unit: '%', target: () => 'No calibrated target' },
  { id: 'temperature', label: 'Temperature', unit: '°C', target: () => 'No calibrated target' },
];

function useLeaflet(
  container: React.RefObject<HTMLDivElement | null>,
  data: FieldOverview | null,
  onSelect: (id: string) => void,
) {
  const map = useRef<L.Map | null>(null);
  const roverMarker = useRef<L.Marker | null>(null);
  const layers = useRef<L.Layer[]>([]);
  const framed = useRef(false);
  const onSelectRef = useRef(onSelect);
  const [error, setError] = useState('');

  useEffect(() => {
    onSelectRef.current = onSelect;
  }, [onSelect]);

  useEffect(() => {
    if (!container.current || map.current) return;
    const instance = L.map(container.current, { zoomControl: true }).setView([11.3921, 77.7342], 17);
    const tileLayer = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 20,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    });
    tileLayer.on('tileerror', () => {
      setError('OpenStreetMap tiles failed to load. Check network connectivity.');
    });
    tileLayer.on('tileload', () => {
      setError(prev => (prev.includes('tiles') ? '' : prev));
    });
    tileLayer.addTo(instance);
    map.current = instance;
    setTimeout(() => instance.invalidateSize(), 0);

    const observer = typeof ResizeObserver !== 'undefined'
      ? new ResizeObserver(() => instance.invalidateSize())
      : null;
    if (observer && container.current) observer.observe(container.current);

    return () => {
      observer?.disconnect();
      instance.remove();
      map.current = null;
      roverMarker.current = null;
      framed.current = false;
    };
  }, [container]);

  useEffect(() => {
    const currentMap = map.current;
    if (!data || !currentMap) return;
    layers.current.forEach(layer => currentMap.removeLayer(layer));
    layers.current = [];
    const add = (layer: L.Layer) => {
      layer.addTo(currentMap);
      layers.current.push(layer);
    };
    const route: L.LatLngExpression[] = data.waypoints.map(w => [w.latitude, w.longitude]);
    if (route.length >= 2) {
      add(L.polyline(route, { color: '#38bdf8', weight: 3, dashArray: '6 8', opacity: 0.8 }));
    }
    for (const wp of data.waypoints) {
      const done = wp.status === 'SAMPLED';
      const circle = L.circleMarker([wp.latitude, wp.longitude], {
        radius: 10, color: done ? '#34d399' : '#f59e0b',
        fillColor: done ? '#10b981' : '#f59e0b', fillOpacity: 0.9, weight: 2,
      });
      circle.bindTooltip(wp.id.replace(/[<>&]/g, ''));
      circle.on('click', () => onSelectRef.current(wp.id));
      add(circle);
    }
    if (data.track.length > 1) {
      add(L.polyline(data.track.map(p => [p.latitude, p.longitude] as L.LatLngExpression),
        { color: '#22c55e', weight: 4, opacity: 0.95 }));
    }
    if (data.rover) {
      const location: [number, number] = [data.rover.latitude, data.rover.longitude];
      const hdg = Math.round(data.rover.heading_deg ?? 0);
      const roverIcon = L.divIcon({
        html: `<div style="position:relative;width:40px;height:40px;display:flex;align-items:center;justify-content:center;">
          <div style="transform:rotate(${hdg}deg);background:#0f172a;border:2px solid #34d399;border-radius:50%;width:34px;height:34px;display:flex;align-items:center;justify-content:center;font-size:16px;box-shadow:0 4px 18px #0008;">
            <span style="display:inline-block;transform:translateY(-1px);color:#34d399;font-weight:900;">▲</span>
          </div>
        </div>`,
        className: '', iconSize: [40, 40], iconAnchor: [20, 20],
      });
      if (!roverMarker.current) {
        roverMarker.current = L.marker(location, { icon: roverIcon }).addTo(currentMap);
      } else {
        roverMarker.current.setLatLng(location);
        roverMarker.current.setIcon(roverIcon);
      }
      roverMarker.current.bindTooltip(`${data.rover.source} · ${data.rover.rover_state} · ${hdg}°`);
    } else if (roverMarker.current) {
      currentMap.removeLayer(roverMarker.current);
      roverMarker.current = null;
    }
    if (!framed.current) {
      const coords: L.LatLngExpression[] = route.length
        ? route
        : data.rover
          ? [[data.rover.latitude, data.rover.longitude]]
          : [];
      if (coords.length) {
        currentMap.fitBounds(L.latLngBounds(coords).pad(0.35), { maxZoom: 18 });
        framed.current = true;
      }
    }
  }, [data]);
  return error;
}

export function FieldIntelligenceView() {
  const [mode, setMode] = useState<'SIMULATED' | 'LIVE'>('SIMULATED');
  const [missionId, setMissionId] = useState('M001');
  const [missions, setMissions] = useState<{ mission_id: string; mission_name: string }[]>([]);
  const [overview, setOverview] = useState<FieldOverview | null>(null);
  const [selectedId, setSelectedId] = useState('');
  const [diagnosis, setDiagnosis] = useState<Diagnosis | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState('');
  const [completed, setCompleted] = useState(false);
  const [working, setWorking] = useState(false);
  const container = useRef<HTMLDivElement>(null);
  const busy = useRef(false);
  const runBaseline = useRef(new Map<string, string | null>());
  const selected = overview?.waypoints.find(w => w.id === selectedId);
  const leafletError = useLeaflet(container, overview, setSelectedId);

  useEffect(() => {
    fetch(API + '/api/missions')
      .then(res => { if (!res.ok) throw new Error('Mission list unavailable'); return res.json(); })
      .then(list => { if (Array.isArray(list)) setMissions(list); })
      .catch(() => setMissions([]));
  }, []);

  const refresh = useCallback(async () => {
    try {
      const res = await fetch(API + '/api/field/overview?mission_id=' +
        encodeURIComponent(missionId) + '&mode=' + mode);
      if (!res.ok) throw new Error('API returned ' + res.status);
      const result = await res.json() as FieldOverview;
      setOverview(result);
      setError('');
    } catch (e) {
      setOverview(null);
      setError('Backend unavailable: ' + String(e) + '. No fake live data will be displayed.');
    }
  }, [mode, missionId]);

  useEffect(() => {
    const initial = setTimeout(() => { void refresh(); }, 0);
    const timer = setInterval(() => void refresh(), 2000);
    return () => { clearTimeout(initial); clearInterval(timer); };
  }, [refresh]);

  useEffect(() => {
    const sampleId = selected?.sample_id;
    if (!sampleId) return;
    let active = true;
    fetch(API + '/api/field/checkpoints/' + encodeURIComponent(sampleId))
      .then(r => { if (!r.ok) throw new Error('Diagnosis unavailable'); return r.json(); })
      .then(v => { if (active) setDiagnosis(v as Diagnosis); })
      .catch(e => { if (active) setError(String(e)); });
    return () => { active = false; };
  }, [selected?.sample_id]);

  useEffect(() => {
    if (mode !== 'SIMULATED' || !running) return;
    const timer = setInterval(async () => {
      if (busy.current) return;
      busy.current = true;
      try {
        const r = await fetch(API + '/api/simulator/step', { method: 'POST' });
        if (!r.ok) throw new Error('Simulation step failed: ' + r.status);
        const body = await r.json();
        if (body.rover_state === 'EMERGENCY_STOP') setRunning(false);
        await refresh();
        // A simulator mission ends when all distinct waypoint samples are recorded.
        // Never rely on the modulo waypoint index: it wraps after the final stop.
        const check = await fetch(API + '/api/field/overview?mission_id=' +
          encodeURIComponent(missionId) + '&mode=SIMULATED');
        if (check.ok) {
          const latest = await check.json() as FieldOverview;
          const newlySampled = latest.waypoints.filter(w => w.sample_id &&
            runBaseline.current.get(w.id) !== w.sample_id).length;
          if (latest.summary.checkpoints_total > 0 &&
              newlySampled >= latest.summary.checkpoints_total) {
            setRunning(false);
            setCompleted(true);
          }
        }
      } catch (e) {
        setRunning(false); setError(String(e));
      } finally { busy.current = false; }
    }, 1100);
    return () => clearInterval(timer);
  }, [mode, running, refresh, missionId]);

  const runFullMission = async () => {
    setRunning(false);
    setWorking(true);
    setCompleted(false);
    setError('');
    try {
      const response = await fetch(API + '/api/simulator/run_mission', { method: 'POST' });
      if (!response.ok) throw new Error('Full mission API returned ' + response.status);
      const report = await response.json() as { completed: boolean; reason: string; steps: number; samples: string[] };
      await refresh();
      if (!report.completed) {
        throw new Error('Mission stopped: ' + report.reason + ' after ' + report.steps + ' steps');
      }
      setCompleted(true);
    } catch (e) {
      setError(String(e));
    } finally {
      setWorking(false);
    }
  };

  const restartMission = async () => {
    setRunning(false);
    setCompleted(false);
    setWorking(true);
    setError('');
    try {
      const r = await fetch(API + '/api/simulator/reset', { method: 'POST' });
      if (!r.ok) throw new Error('Reset failed: ' + r.status);
      runBaseline.current = new Map(overview?.waypoints.map(w => [w.id, w.sample_id]) || []);
      await refresh();
      setRunning(true);
    } catch (e) {
      setError(String(e));
    } finally {
      setWorking(false);
    }
  };

  const action = async (path: string) => {
    setWorking(true);
    try {
      const r = await fetch(API + path, { method: 'POST' });
      if (!r.ok) throw new Error('Request failed: ' + r.status);
      await refresh();
    } catch (e) { setError(String(e)); }
    finally { setWorking(false); }
  };

  return (
    <div className="space-y-5 pb-12">
      <div className="flex flex-wrap gap-4 items-center justify-between">
        <div>
          <h2 className="text-2xl font-black flex items-center gap-2"><MapPinned className="text-emerald-400" /> Field Intelligence & Checkpoints</h2>
          <p className="text-sm text-slate-400 mt-1">Mission navigation, per-checkpoint soil diagnosis and research-only nutrient estimates.</p>
        </div>
        <div className="flex gap-2 items-center">
          <button onClick={() => { setMode('SIMULATED'); setRunning(false); setCompleted(false); }} className={'px-3 py-2 rounded-lg border text-sm ' + (mode === 'SIMULATED' ? 'border-emerald-500 text-emerald-300 bg-emerald-500/10' : 'border-slate-700')}>Simulation</button>
          <button onClick={() => { setMode('LIVE'); setRunning(false); setCompleted(false); }} className={'px-3 py-2 rounded-lg border text-sm ' + (mode === 'LIVE' ? 'border-emerald-500 text-emerald-300 bg-emerald-500/10' : 'border-slate-700')}>Live GPS reports</button>
          <a href={API + '/api/field/report.csv?mission_id=' + encodeURIComponent(missionId) + '&mode=' + mode} className="rounded-lg border border-sky-700 px-3 py-2 text-xs font-semibold text-sky-300 hover:bg-sky-900/40">Export CSV</a>
          <button title="Refresh" onClick={() => void refresh()} className="rounded-lg border border-slate-700 p-2"><RefreshCw size={18}/></button>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-3 text-xs">
        <label className="text-slate-300">Mission <select value={missionId} onChange={e => { setMissionId(e.target.value); setSelectedId(''); setCompleted(false); setRunning(false); }} className="bg-slate-900 border border-slate-700 rounded px-2 py-1.5 ml-2 max-w-[230px]">
          {!missions.some(m => m.mission_id === missionId) && <option value={missionId}>{missionId} (demo)</option>}
          {missions.map(m => <option key={m.mission_id} value={m.mission_id}>{m.mission_name || m.mission_id}</option>)}
        </select></label>
        <span className="px-2 py-1 bg-slate-800 rounded">Mode: {mode}</span>
        <span className={'px-2 py-1 rounded ' + (overview?.connection === 'STALE' ? 'bg-amber-500/20 text-amber-300 border border-amber-500/40' : 'bg-slate-800')}>
          Connection: {overview?.connection || 'UNKNOWN'}
        </span>
        <span className="px-2 py-1 bg-slate-800 rounded">{overview?.summary.checkpoints_completed || 0}/{overview?.summary.checkpoints_total || 0} checkpoints ({overview?.summary.progress_pct ?? 0}%)</span>
        <span className="px-2 py-1 bg-slate-800 rounded">{overview?.summary.sample_count || 0} recorded samples</span>
      </div>
      {overview && overview.summary.checkpoints_total > 0 && (
        <div className="w-full bg-slate-900 border border-slate-800 rounded-full h-2 overflow-hidden">
          <div className="bg-emerald-500 h-2 transition-all duration-300" style={{ width: `${overview.summary.progress_pct ?? 0}%` }} />
        </div>
      )}
      {overview?.connection === 'STALE' && (
        <div className="text-xs border border-amber-500/40 bg-amber-500/10 text-amber-200 rounded-xl p-3 flex gap-2 items-center">
          <AlertTriangle size={16} className="text-amber-400 shrink-0" />
          Stale live telemetry warning: latest authenticated GPS report is older than 20 seconds ({overview.rover?.last_seen_age_s}s ago).
        </div>
      )}
      {completed && <div className="text-sm border border-emerald-500/40 bg-emerald-500/10 text-emerald-300 rounded-xl p-3">All recorded checkpoints completed. The simulation is paused. Use Reset to restart the state machine; existing database samples remain preserved.</div>}
      {error && <div className="text-sm border border-rose-500/40 bg-rose-500/10 text-rose-300 rounded-xl p-3 flex gap-2"><AlertTriangle size={18}/>{error}</div>}
      {mode === 'SIMULATED' && missionId !== 'M001' && <p className="text-xs text-amber-300">Automated simulator controls are currently linked to the M001 demonstration mission only. Other missions display their recorded checkpoints and live data, without fake simulator movement.</p>}
      {mode === 'LIVE' && <div className="text-xs bg-sky-900/30 border border-sky-700/40 text-sky-200 rounded-lg p-3">Live mode displays authenticated position reports only. It cannot make the ESP32's placeholder GPS or sensor readings real. Integrate a genuine GNSS/Modbus publisher to enable physical tracking.</div>}
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
        <section className="xl:col-span-2 bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden">
          <div className="p-4 flex flex-wrap justify-between items-center gap-2">
            <div><h3 className="font-bold">Field map</h3><p className="text-xs text-slate-400">Blue dashed route: planned checkpoints · Green trail: reported movement</p></div>
            <div className="text-xs text-slate-300 flex flex-wrap items-center gap-3">
              <span className="flex items-center gap-1.5"><Bot size={16} className="text-emerald-400" />{overview?.rover?.rover_state || 'No position'}</span>
              {overview?.rover && (
                <>
                  <span className="font-mono text-slate-400">{overview.rover.latitude.toFixed(5)}, {overview.rover.longitude.toFixed(5)}</span>
                  <span className="font-mono text-slate-400">Hdg {Math.round(overview.rover.heading_deg ?? 0)}°</span>
                  {overview.rover.speed_mps != null && <span className="font-mono text-slate-400">{overview.rover.speed_mps.toFixed(1)} m/s</span>}
                  {overview.rover.gps_fix && <span className="text-sky-300">{overview.rover.gps_fix}{overview.rover.horizontal_accuracy_m != null ? ` (±${overview.rover.horizontal_accuracy_m}m)` : ''}</span>}
                  {overview.rover.battery_soc != null && <span className="text-emerald-300">Batt {overview.rover.battery_soc.toFixed(0)}%</span>}
                  {overview.rover.last_seen_age_s != null && <span className="text-slate-400">Seen {overview.rover.last_seen_age_s}s ago</span>}
                </>
              )}
            </div>
          </div>
          <div ref={container} className="w-full bg-slate-800" style={{ height: 480 }} aria-label="Interactive map of rover waypoints" />
          {leafletError && <p className="p-3 text-amber-300 text-xs">{leafletError}</p>}
          <div className="p-4 flex flex-wrap items-center gap-2">
            {mode === 'SIMULATED' && <>
              <button disabled={working || missionId !== 'M001'} onClick={() => { if (!running) runBaseline.current = new Map(overview?.waypoints.map(w => [w.id, w.sample_id]) || []); setCompleted(false); setRunning(!running); }} className="flex gap-2 items-center px-4 py-2 rounded-lg bg-emerald-600 text-slate-950 font-bold text-sm disabled:opacity-50">{running ? <CircleStop size={16}/> : <Play size={16}/>} {running ? 'Pause Mission' : (overview?.summary.checkpoints_completed ? 'Resume Mission' : 'Start Mission')}</button>
              <button disabled={working || running || missionId !== 'M001'} onClick={() => void restartMission()} className="px-3 py-2 rounded-lg bg-emerald-900/60 border border-emerald-500/40 text-emerald-200 font-semibold text-sm disabled:opacity-50">Restart Mission</button>
              <button disabled={working || running || missionId !== 'M001'} onClick={() => void runFullMission()} className="px-3 py-2 rounded-lg bg-sky-700 text-white font-semibold text-sm disabled:opacity-50">Instant 8-Point Demo</button>
              <button disabled={working} onClick={() => { setRunning(false); setCompleted(false); void action('/api/simulator/reset'); }} className="px-3 py-2 rounded-lg bg-slate-700 text-sm">Reset</button>
              <button disabled={working} onClick={() => { setRunning(false); void action('/api/simulator/estop'); }} className="px-3 py-2 rounded-lg bg-rose-700 text-sm font-semibold">Emergency stop</button>
            </>}
            <span className="text-xs text-slate-400">Map tiles © OpenStreetMap contributors</span>
          </div>
        </section>
        <section className="bg-slate-900 border border-slate-800 rounded-2xl p-4">
          <h3 className="font-bold mb-3">Checkpoints</h3>
          <div className="space-y-2 max-h-[525px] overflow-y-auto">
            {overview?.waypoints.length ? overview.waypoints.map((wp, i) =>
              <button key={wp.id} onClick={() => setSelectedId(wp.id)} className={'w-full text-left p-3 rounded-xl border ' + (wp.id === selectedId ? 'border-emerald-500 bg-emerald-500/10' : 'border-slate-700 bg-slate-800/40 hover:bg-slate-800')}>
                <div className="flex justify-between gap-2"><span className="font-semibold text-sm">{i + 1}. {wp.id}</span><span className={'text-xs ' + (wp.status === 'SAMPLED' ? 'text-emerald-300' : 'text-amber-300')}>{wp.status}</span></div>
                <p className="text-xs text-slate-400 mt-1">{wp.description}</p>
                {wp.source && <p className="text-[10px] text-slate-500 mt-1">Source: {wp.source}</p>}
              </button>
            ) : <p className="text-xs text-slate-400">No planned checkpoints for this mission.</p>}
          </div>
        </section>
      </div>
      <section className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-4">
        <div className="flex items-center gap-2"><FlaskConical className="text-sky-400"/><h3 className="font-bold text-lg">Checkpoint analysis {selected ? '— ' + selected.id : ''}</h3></div>
        {!selected && <p className="text-sm text-slate-400">Select a checkpoint on the map or in the list to compare its soil readings against configured mulberry targets.</p>}
        {selected && !selected.sample_id && <p className="text-amber-300 text-sm">This checkpoint has not produced a recorded sample. Values and recommendations will appear only after sampling.</p>}
        {diagnosis && selected?.sample_id === diagnosis.sample_id && <>
          <div className="flex gap-2 flex-wrap text-xs">
            <span className="rounded bg-slate-800 px-2 py-1">Sample: {diagnosis.sample_id}</span>
            <span className="rounded bg-slate-800 px-2 py-1">Source: {diagnosis.source}</span>
            <span className="rounded bg-slate-800 px-2 py-1">Diagnosis: {diagnosis.analysis.overall_soil_status}</span>
            {diagnosis.timestamp && <span className="rounded bg-slate-800 px-2 py-1">Sampled: {new Date(diagnosis.timestamp).toLocaleString()}</span>}
            {diagnosis.coordinates && <span className="rounded bg-slate-800 px-2 py-1 font-mono">{diagnosis.coordinates.latitude.toFixed(5)}, {diagnosis.coordinates.longitude.toFixed(5)}</span>}
          </div>
          {diagnosis.findings && diagnosis.findings.length > 0 && (
            <ul className="text-xs text-slate-300 bg-slate-800/60 border border-slate-700/60 rounded-xl p-3 space-y-1 list-disc list-inside">
              {diagnosis.findings.map((f, idx) => <li key={idx}>{f}</li>)}
            </ul>
          )}
          <div className="overflow-x-auto"><table className="w-full text-sm text-left"><thead className="text-slate-400 border-b border-slate-700"><tr><th className="py-2">Parameter</th><th>Measured</th><th>Configured target</th><th>Status</th><th>Explanation</th></tr></thead><tbody>
            {metrics.map(item => {
              const val = diagnosis.measured[item.id];
              let st = val == null ? 'NOT MEASURED' : 'RECORDED';
              let exp = val == null ? 'Not measured by probe; no mock substitution.' : 'Within recorded sensor telemetry.';
              if (val != null && item.id === 'ph') {
                st = diagnosis.analysis.ph_status;
                exp = st === 'OPTIMAL' ? 'Optimal for mulberry nutrient uptake.' : st === 'LOW' ? 'Acidic; check lab lime requirement.' : 'Alkaline; check lab gypsum/flushing.';
              } else if (val != null && item.id === 'ec') {
                st = diagnosis.analysis.ec_status;
                exp = st === 'HIGH' ? 'Elevated salinity risk for mulberry roots.' : 'Normal salinity level.';
              } else if (val != null && item.id === 'nitrogen') {
                st = diagnosis.analysis.n_deficiency > 0 ? 'DEFICIENT' : 'SUFFICIENT';
                exp = diagnosis.analysis.n_deficiency > 0 ? `Shortfall ${fmt(diagnosis.analysis.n_deficiency)} vs configured target.` : 'Meets configured N target.';
              } else if (val != null && item.id === 'phosphorus') {
                st = diagnosis.analysis.p_deficiency > 0 ? 'DEFICIENT' : 'SUFFICIENT';
                exp = diagnosis.analysis.p_deficiency > 0 ? `Shortfall ${fmt(diagnosis.analysis.p_deficiency)} vs configured target.` : 'Meets configured P target.';
              } else if (val != null && item.id === 'potassium') {
                st = diagnosis.analysis.k_deficiency > 0 ? 'DEFICIENT' : 'SUFFICIENT';
                exp = diagnosis.analysis.k_deficiency > 0 ? `Shortfall ${fmt(diagnosis.analysis.k_deficiency)} vs configured target.` : 'Meets configured K target.';
              }
              return (
                <tr key={item.id} className="border-b border-slate-800">
                  <td className="py-3 font-medium">{item.label}</td>
                  <td className="font-mono">{fmt(val)} {val != null ? item.unit : ''}</td>
                  <td className="text-slate-400">{item.target(diagnosis.targets)} {item.unit}</td>
                  <td><span className="text-xs px-2 py-0.5 rounded bg-slate-800">{st}</span></td>
                  <td className="text-xs text-slate-400">{exp}</td>
                </tr>
              );
            })}
          </tbody></table></div>
          <div className="flex justify-end">
            <a href="#/dashboard?tab=soil" className="text-xs font-semibold text-sky-300 hover:text-sky-200 underline">
              Open full Soil Intelligence analysis & calibration →
            </a>
          </div>
          <div className="flex flex-wrap gap-3 text-sm"><span className="bg-slate-800 rounded p-2">pH: {diagnosis.analysis.ph_status}</span><span className="bg-slate-800 rounded p-2">Salinity: {diagnosis.analysis.ec_status}</span><span className="bg-slate-800 rounded p-2">N/P/K deficit: {fmt(diagnosis.analysis.n_deficiency)} / {fmt(diagnosis.analysis.p_deficiency)} / {fmt(diagnosis.analysis.k_deficiency)}</span></div>
          <div>
            <h4 className="font-semibold flex items-center gap-2"><Sprout size={17} className="text-emerald-400"/> Indicative nutrient estimates</h4>
            <div className="grid sm:grid-cols-3 gap-3 mt-3">
              {diagnosis.recommendations.nutrients.map(n => <div key={n.name} className="bg-slate-800 border border-slate-700 rounded-xl p-3"><p className="text-slate-400 text-xs">{n.name}</p><p className="text-xl font-bold">{fmt(n.amount_kg_ha)} <span className="text-xs font-normal">kg/ha*</span></p></div>)}
            </div>
            <p className="text-xs text-amber-300 mt-3">{diagnosis.recommendations.warning}</p>
          </div>
          <div className="p-3 bg-slate-800 rounded-lg text-sm"><h4 className="font-semibold mb-1">Pesticide recommendation: Not assessed</h4><p className="text-xs text-slate-400">{diagnosis.recommendations.pesticide_reason}</p></div>
          <p className="text-[11px] text-slate-500">* Existing agronomy engine assumptions have not been field-calibrated. Unit conversions must be verified before use.</p>
        </>}
      </section>
    </div>
  );
}
