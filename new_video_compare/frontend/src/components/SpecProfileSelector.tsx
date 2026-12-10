import React, { useCallback, useEffect, useMemo, useState } from "react";
import { compareApi } from "../services/api";
import { ProfileOption } from "../types";
import SpecProfileWizardModal from "./SpecProfileWizardModal";

interface SpecProfileSelectorProps {
  profileId: string;
  expectedDurationS: string;
  onProfileChange: (profileId: string) => void;
  onExpectedDurationChange: (durationS: string) => void;
  disabled?: boolean;
}

const SpecProfileSelector: React.FC<SpecProfileSelectorProps> = ({
  profileId,
  expectedDurationS,
  onProfileChange,
  onExpectedDurationChange,
  disabled = false,
}) => {
  const [profiles, setProfiles] = useState<ProfileOption[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [wizardOpen, setWizardOpen] = useState(false);

  const fetchProfiles = useCallback(() => {
    setLoading(true);
    return compareApi
      .getSpecProfiles()
      .then((data) => {
        setProfiles(Array.isArray(data) ? data : []);
        setLoadError(null);
      })
      .catch(() => {
        setProfiles([]);
        setLoadError("Nie udało się pobrać listy profili specyfikacji.");
      })
      .finally(() => {
        setLoading(false);
      });
  }, []);

  useEffect(() => {
    fetchProfiles();
  }, [fetchProfiles]);

  const selectedProfile = useMemo(
    () => profiles.find((p) => p.profile_id === profileId) || null,
    [profiles, profileId]
  );

  const handleSelectChange = (nextProfileId: string) => {
    onProfileChange(nextProfileId);
    const nextProfile = profiles.find((p) => p.profile_id === nextProfileId);
    if (!nextProfile?.requires_order_duration) {
      onExpectedDurationChange("");
    }
  };

  return (
    <div className="space-y-3 rounded-xl border border-slate-200 dark:border-white/10 bg-slate-50 dark:bg-[#12131c] p-4">
      <div>
        <label
          htmlFor="spec-profile-select"
          className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1.5"
        >
          Profil specyfikacji technicznej (opcjonalny)
        </label>
        <div className="flex items-center gap-2">
          <select
            id="spec-profile-select"
            value={profileId}
            onChange={(e) => handleSelectChange(e.target.value)}
            disabled={disabled || loading}
            className="block flex-1 px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#161824] text-slate-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-indigo-500"
          >
            <option value="auto">
              {loading
                ? "Ładowanie profili..."
                : "Automatycznie wykryj z pliku / zlecenia"}
            </option>
            <option value="none">Wyłącz walidację specyfikacji</option>
            {profiles.map((p) => (
              <option key={p.profile_id} value={p.profile_id}>
                {p.profile_id} — {p.description}
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={() => setWizardOpen(true)}
            disabled={disabled || loading}
            className="shrink-0 px-3 py-2 text-xs font-bold rounded-lg border border-indigo-300 dark:border-indigo-500/40 bg-indigo-50 dark:bg-indigo-500/15 text-indigo-700 dark:text-indigo-300 hover:bg-indigo-100 dark:hover:bg-indigo-500/25 disabled:opacity-50"
          >
            + Nowy profil
          </button>
        </div>
        {loadError && (
          <p className="mt-1 text-xs text-amber-600 dark:text-amber-400">{loadError}</p>
        )}
        {profileId === "auto" && !loadError && (
          <p className="mt-1.5 text-xs text-slate-500 dark:text-slate-400">
            System automatycznie dobierze profil oraz czas trwania z nazwy pliku i metadanych wideo.
          </p>
        )}
        {selectedProfile && (
          <p className="mt-1.5 text-xs text-slate-500 dark:text-slate-400">
            {selectedProfile.description} (v{selectedProfile.version})
          </p>
        )}
      </div>

      {selectedProfile?.requires_order_duration && (
        <div>
          <label
            htmlFor="expected-order-duration"
            className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1.5"
          >
            Oczekiwany czas trwania ze zlecenia (s)
          </label>
          <input
            id="expected-order-duration"
            type="number"
            step="0.01"
            min="0.01"
            value={expectedDurationS}
            onChange={(e) => onExpectedDurationChange(e.target.value)}
            disabled={disabled}
            placeholder="np. 15 lub 30"
            className="block w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#161824] text-slate-900 dark:text-white placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
          <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
            Wybrany profil weryfikuje czas trwania względem zlecenia. Pozostaw puste, jeśli nieznany (oznaczy kontrolę do ręcznej weryfikacji).
          </p>
        </div>
      )}
      <SpecProfileWizardModal
        isOpen={wizardOpen}
        profiles={profiles}
        initialBaseProfileId={
          profileId !== "auto" && profileId !== "none" ? profileId : undefined
        }
        onClose={() => setWizardOpen(false)}
        onCreated={(created) => {
          fetchProfiles();
          onProfileChange(created.profile_id);
          if (!created.requires_order_duration) {
            onExpectedDurationChange("");
          }
        }}
      />
    </div>
  );
};

export default SpecProfileSelector;
