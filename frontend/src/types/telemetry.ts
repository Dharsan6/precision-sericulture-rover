export type RoverState =
  | 'TRANSIT'
  | 'DEPLOYMENT'
  | 'INTERROGATION'
  | 'RETRACTION'
  | 'EMERGENCY_STOP';

export interface SoilObservation {
  id?: number;
  sample_id: string;
  mission_id: string;
  timestamp: string;
  latitude: number;
  longitude: number;
  altitude: number;
  ph: number;
  ec: number;
  moisture: number;
  nitrogen: number;
  phosphorus: number;
  potassium: number;
  rover_state: RoverState | string;
  is_valid: boolean;
  created_at?: string;
}

export interface AgronomicAnalysis {
  sample_id: string;
  mission_id: string;
  timestamp: string;
  latitude: number;
  longitude: number;
  ph: number;
  ph_status: 'LOW' | 'OPTIMAL' | 'HIGH';
  ec: number;
  ec_status: 'NORMAL' | 'HIGH';
  moisture: number;
  nitrogen: number;
  n_deficiency: number;
  phosphorus: number;
  p_deficiency: number;
  potassium: number;
  k_deficiency: number;
  overall_soil_status: 'SUFFICIENT' | 'DEFICIENT' | 'SEVERE_DEFICIENCY';
}

export interface SpatialPredictionPoint {
  grid_x: number;
  grid_y: number;
  latitude: number;
  longitude: number;
  predicted_n_deficiency: number;
  predicted_p_deficiency: number;
  predicted_k_deficiency: number;
  predicted_ph: number;
  predicted_ec: number;
}

export interface SpatialGridResponse {
  model_type: 'IDW' | 'RandomForest' | 'EfficientNet';
  timestamp: string;
  total_grid_points: number;
  predictions: SpatialPredictionPoint[];
}

export interface FertilizerPrescriptionZone {
  zone_id: string;
  center_lat: number;
  center_lon: number;
  n_deficiency: number;
  p_deficiency: number;
  k_deficiency: number;
  priority: 'HIGH' | 'MODERATE' | 'LOW';
  recommendation_note: string;
}

export interface PlantationSummary {
  total_samples: number;
  total_missions: number;
  current_rover_state: string;
  latest_gps: {
    latitude: number;
    longitude: number;
  };
  avg_ph: number;
  avg_ec: number;
  avg_moisture: number;
  total_n_deficiency: number;
  total_p_deficiency: number;
  total_k_deficiency: number;
  system_status: string;
}

/**
 * Canonical rover simulator status contract.
 *
 * Mirrors backend/app/schemas/telemetry.py -> RoverSimulatorStatusResponse
 * (GET/POST /api/simulator/status|step). E-stop is represented exclusively by
 * rover_state === 'EMERGENCY_STOP' and hardware.estop — there is no separate
 * is_estop flag and no step_index (the state machine exposes no step counter).
 * Actuator/limit-switch data lives in `hardware` exactly as the simulator's
 * HAL (MockRover.get_hardware_status) produces it.
 */
export interface RoverSimulatorStatus {
  rover_state: RoverState | string;
  mission_id: string;
  current_waypoint: {
    id: string;
    lat: number;
    lon: number;
    desc: string;
  };
  waypoint_index: number;
  total_waypoints: number;
  gps: {
    latitude: number;
    longitude: number;
    altitude: number;
    fix: string;
    satellites: number;
  };
  hardware: {
    linear_vel: number;
    angular_vel: number;
    heading_deg: number;
    actuator_position: string;
    probe_depth_cm: number;
    top_limit: boolean;
    bottom_limit: boolean;
    estop: boolean;
    battery_soc: number;
    motor_current_ma: number;
    actuator_current_ma: number;
    wifi_rssi_dbm: number;
  };
  latest_telemetry?: SoilObservation;
  logs: Array<{
    time: string;
    message: string;
    level: string;
    state: string;
  }>;
}
