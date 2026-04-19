export default function Home() {
  return (
    <main className="flex h-screen w-screen items-center justify-center bg-surface-900">
      <div className="text-center">
        <h1 className="text-4xl font-mono font-bold text-accent-cyan tracking-widest uppercase">
          Project Voyage
        </h1>
        <p className="mt-3 text-slate-400 text-sm tracking-wide">
          Logistics Intelligence Platform — Phase 0 Online
        </p>
        <div className="mt-6 flex gap-4 justify-center text-xs text-slate-500">
          <a href="http://localhost:8000/docs" className="hover:text-accent-blue transition-colors">
            API Docs →
          </a>
          <a href="http://localhost:5001" className="hover:text-accent-blue transition-colors">
            MLflow →
          </a>
          <a href="http://localhost:3001" className="hover:text-accent-blue transition-colors">
            Grafana →
          </a>
        </div>
      </div>
    </main>
  );
}
