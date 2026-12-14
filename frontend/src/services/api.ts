import type {
  PlantationSummary,
  SoilObservation,
  AgronomicAnalysis,
  SpatialGridResponse,
  FertilizerPrescriptionZone,
  RoverSimulatorStatus
} from '../types/telemetry';
import {
  MOCK_SUMMARY,
  MOCK_SAMPLES,
  MOCK_ANALYSIS_LIST,
  MOCK_SPATIAL_RESPONSES,
  MOCK_PRESCRIPTIONS,
  MOCK_ROVER_STATUS
} from '../mock/mockData';

export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000').replace(/\/$/, '');

let forceMockMode = false;
let isBackendReachable = false;
let mockRoverState = { ...MOCK_ROVER_STATUS };

const listeners: Array<(isMock: boolean, isConnected: boolean) => void> = [];

export const subscribeConnectionState = (fn: (isMock: boolean, isConnected: boolean) => void) => {
  listeners.push(fn);
  fn(forceMockMode, isBackendReachable);
  return () => {
    const idx = listeners.indexOf(fn);
    if (idx !== -1) listeners.splice(idx, 1);
  };
};

const notifyListeners = () => {
  listeners.forEach(fn => fn(forceMockMode, isBackendReachable));
};

export const setForceMockMode = (val: boolean) => {
  forceMockMode = val;
  notifyListeners();
};

export const getForceMockMode = () => forceMockMode;
export const getIsBackendConnected = () => isBackendReachable;

const setReachable = (reachable: boolean) => {
  if (isBackendReachable !== reachable) {
    isBackendReachable = reachable;
    notifyListeners();
  }
};

async function fetchBackendJson<T>(path: string, init?: RequestInit): Promise<T> {
  try {
    const res = await fetch(`${API_BASE_URL}${path}`, init);
    if (!res.ok) {
      throw new Error(`API ${path} returned HTTP ${res.status}`);
    }
    setReachable(true);
    return (await res.json()) as T;
  } catch (err) {
    setReachable(false);
    throw err instanceof Error ? err : new Error(String(err));
  }
}

export const checkBackendHealth = async (): Promise<boolean> => {
  try {
    const controller = new AbortController();
    const id = setTimeout(() => controller.abort(), 2000);
    const res = await fetch(`${API_BASE_URL}/health`, { signal: controller.signal });
    clearTimeout(id);
    if (res.ok) {
      setReachable(true);
      return true;
    }
  } catch {
    // Backend unreachable
  }
  setReachable(false);
  return false;
};

export const apiService = {
  getSummary: async (): Promise<PlantationSummary> => {
    if (forceMockMode) return MOCK_SUMMARY;
    return fetchBackendJson<PlantationSummary>('/api/plantation/summary');
  },

  getTelemetry: async (limit: number = 100): Promise<SoilObservation[]> => {
    if (forceMockMode) return MOCK_SAMPLES.slice(0, limit);
    return fetchBackendJson<SoilObservation[]>(`/api/telemetry?limit=${limit}`);
  },

  getSampleAnalysis: async (sampleId: string): Promise<AgronomicAnalysis | null> => {
    if (forceMockMode) {
      return MOCK_ANALYSIS_LIST.find(a => a.sample_id === sampleId) || MOCK_ANALYSIS_LIST[0];
    }
    return fetchBackendJson<AgronomicAnalysis>(`/api/analysis/${encodeURIComponent(sampleId)}`);
  },

  getSpatialPredictions: async (modelType: 'IDW' | 'RandomForest' | 'EfficientNet'): Promise<SpatialGridResponse> => {
    if (forceMockMode) {
      return MOCK_SPATIAL_RESPONSES[modelType] || MOCK_SPATIAL_RESPONSES.IDW;
    }
    return fetchBackendJson<SpatialGridResponse>(`/api/predictions?model_type=${encodeURIComponent(modelType)}`);
  },

  getPrescriptions: async (): Promise<FertilizerPrescriptionZone[]> => {
    if (forceMockMode) return MOCK_PRESCRIPTIONS;
    return fetchBackendJson<FertilizerPrescriptionZone[]>('/api/prescriptions');
  },

  getSimulatorStatus: async (): Promise<RoverSimulatorStatus> => {
    if (forceMockMode) return mockRoverState;
    return fetchBackendJson<RoverSimulatorStatus>('/api/simulator/status');
  },

  stepSimulator: async (): Promise<RoverSimulatorStatus> => {
    if (!forceMockMode) {
      return fetchBackendJson<RoverSimulatorStatus>('/api/simulator/step', { method: 'POST' });
    }

    const states: ('TRANSIT' | 'DEPLOYMENT' | 'INTERROGATION' | 'RETRACTION')[] = [
      'TRANSIT', 'DEPLOYMENT', 'INTERROGATION', 'RETRACTION'
    ];
    const currentIndex = states.indexOf(mockRoverState.rover_state as 'TRANSIT' | 'DEPLOYMENT' | 'INTERROGATION' | 'RETRACTION');
    const nextState = states[(currentIndex + 1) % states.length];

    const probeDown = nextState === 'INTERROGATION' || nextState === 'RETRACTION';
    mockRoverState = {
      ...mockRoverState,
      rover_state: nextState,
      waypoint_index:
        nextState === 'TRANSIT' && mockRoverState.rover_state === 'RETRACTION'
          ? (mockRoverState.waypoint_index + 1) % mockRoverState.total_waypoints
          : mockRoverState.waypoint_index,
      hardware: {
        ...mockRoverState.hardware,
        actuator_position: probeDown ? 'BOTTOM' : 'TOP',
        probe_depth_cm: probeDown ? 15.0 : 0.0,
        top_limit: !probeDown,
        bottom_limit: probeDown
      }
    };

    return mockRoverState;
  },

  runSimulatorMission: async (): Promise<{ completed: boolean; reason: string; steps: number; samples: string[]; status: RoverSimulatorStatus }> => {
    if (forceMockMode) {
      return { completed: true, reason: 'MOCK_SIMULATION', steps: 32, samples: [], status: mockRoverState };
    }
    return fetchBackendJson('/api/simulator/run_mission', { method: 'POST' });
  },

  resetSimulator: async (): Promise<RoverSimulatorStatus> => {
    if (!forceMockMode) {
      await fetchBackendJson('/api/simulator/reset', { method: 'POST' });
      return apiService.getSimulatorStatus();
    }
    mockRoverState = {
      ...MOCK_ROVER_STATUS,
      rover_state: 'TRANSIT',
      waypoint_index: 0,
      hardware: {
        ...MOCK_ROVER_STATUS.hardware,
        actuator_position: 'TOP',
        probe_depth_cm: 0.0,
        top_limit: true,
        bottom_limit: false,
        estop: false
      }
    };
    return mockRoverState;
  },

  estopSimulator: async (): Promise<RoverSimulatorStatus> => {
    if (!forceMockMode) {
      await fetchBackendJson('/api/simulator/estop', { method: 'POST' });
      return apiService.getSimulatorStatus();
    }
    mockRoverState = {
      ...mockRoverState,
      rover_state: 'EMERGENCY_STOP',
      hardware: { ...mockRoverState.hardware, estop: true }
    };
    return mockRoverState;
  }
};
