import React from 'react';
import {
  LayoutDashboard,
  Bot,
  Sprout,
  MapPin,
  FileSpreadsheet,
  Database,
  FlaskConical,
  Cpu,
  Home
} from 'lucide-react';

interface NavbarProps {
  activeTab: string;
  setActiveTab: (tab: string) => void;
  onReturnHome?: () => void;
}

export const Navbar: React.FC<NavbarProps> = ({ activeTab, setActiveTab, onReturnHome }) => {
  const navItems = [
    { id: 'overview', label: 'Dashboard', icon: LayoutDashboard },
    { id: 'rover', label: 'Rover Telemetry & State', icon: Bot },
    { id: 'field', label: 'Field Map & Checkpoints', icon: MapPin },
    { id: 'soil', label: 'Soil Intelligence', icon: FlaskConical },
    { id: 'agronomy', label: 'Mulberry Agronomy', icon: Sprout },
    { id: 'spatial', label: 'Spatial ML Predictions', icon: MapPin },
    { id: 'prescriptions', label: 'Fertilizer Prescriptions', icon: FileSpreadsheet },
    { id: 'samples', label: 'Soil Observations', icon: Database },
  ];

  return (
    <aside className="w-64 bg-slate-900/90 border-r border-slate-800 flex flex-col justify-between h-screen sticky top-0 z-40">
      <div>
        {/* Brand Header */}
        <div className="p-4 border-b border-slate-800/80 flex items-center justify-between">
          <div 
            onClick={onReturnHome}
            className="flex items-center space-x-3 cursor-pointer group"
            title="Click to return to Landing Page"
          >
            <div className="w-10 h-10 rounded-xl bg-gradient-to-tr from-emerald-600 to-teal-400 flex items-center justify-center shadow-lg shadow-emerald-900/40 text-slate-950 font-extrabold text-xl group-hover:scale-105 transition-transform">
              <Sprout className="w-6 h-6 text-slate-950" />
            </div>
            <div>
              <h1 className="font-bold text-white tracking-wide text-base leading-tight group-hover:text-emerald-400 transition-colors">PRECISION</h1>
              <p className="text-xs text-emerald-400 font-semibold tracking-wider">SERICULTURE AI</p>
            </div>
          </div>
          
          {onReturnHome && (
            <button 
              onClick={onReturnHome}
              className="flex items-center space-x-1.5 px-2.5 py-1 bg-slate-800/80 hover:bg-slate-750 border border-slate-700/80 hover:border-emerald-500/40 rounded-lg text-xs font-semibold text-slate-300 hover:text-emerald-400 transition-all cursor-pointer shadow-xs"
              title="Return to Landing Page"
            >
              <Home className="w-3.5 h-3.5 text-emerald-400" />
              <span>Home</span>
            </button>
          )}
        </div>

        {/* Subtitle */}
        <div className="px-5 py-3 bg-slate-950/50 border-b border-slate-800/50 text-[11px] text-slate-400 flex items-center justify-between">
          <span className="font-medium text-slate-400">Mulberry (*Morus alba*)</span>
          <span className="bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 px-1.5 py-0.5 rounded font-mono">4WD Rover</span>
        </div>

        {/* Nav Items */}
        <nav className="p-3 space-y-1">
          {onReturnHome && (
            <button
              onClick={onReturnHome}
              className="w-full mb-2.5 flex items-center space-x-3 px-3.5 py-2.5 rounded-lg font-semibold text-sm text-emerald-400 bg-emerald-950/50 hover:bg-emerald-900/60 border border-emerald-500/30 hover:border-emerald-400/60 transition-all duration-200 cursor-pointer shadow-xs group"
            >
              <Home className="w-4 h-4 text-emerald-400 group-hover:-translate-x-0.5 transition-transform" />
              <span>← Back to Landing Page</span>
            </button>
          )}

          {navItems.map(item => {
            const Icon = item.icon;
            const isActive = activeTab === item.id;
            return (
              <button
                key={item.id}
                onClick={() => setActiveTab(item.id)}
                className={`w-full flex items-center space-x-3 px-3.5 py-2.5 rounded-lg font-medium text-sm transition-all duration-200 ${
                  isActive
                    ? 'bg-emerald-500/15 text-emerald-400 border border-emerald-500/30 shadow-md shadow-emerald-950/20'
                    : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/50 border border-transparent'
                }`}
              >
                <Icon className={`w-4 h-4 ${isActive ? 'text-emerald-400' : 'text-slate-500'}`} />
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>
      </div>

      {/* Footer Metadata */}
      <div className="p-4 border-t border-slate-800/80 bg-slate-950/40">
        <div className="flex items-center space-x-2 text-xs text-slate-400">
          <Cpu className="w-4 h-4 text-emerald-400" />
          <span className="font-mono text-[11px]">Hardware State Machine</span>
        </div>
        <p className="text-[10px] text-slate-500 mt-1">Rack & Pinion Modbus RTU RS485</p>
      </div>
    </aside>
  );
};
