import { HumanVerdictReport } from "../types";
import { Language } from "./translations";

const SPEC_STATUS_EN_BY_VERDICT: Record<HumanVerdictReport["verdict"], string> = {
  PASS: "Compliant",
  FAIL: "Non-compliant",
  REVIEW: "Needs Review",
  NOT_APPLICABLE: "Not Applicable",
  NO_PROFILE: "No Profile",
  ERROR: "Error",
};

const SPEC_STATUS_EN_BY_LABEL: Record<string, string> = {
  "Zgodny ze specyfikacją": "Compliant",
  "Niezgodny ze specyfikacją": "Non-compliant",
  "Wymaga weryfikacji": "Needs Review",
  "Do weryfikacji": "Needs Review",
  "Nie dotyczy": "Not Applicable",
  "Brak profilu": "No Profile",
  "Błąd": "Error",
  "Błąd walidacji": "Error",
  "Pominięto": "Skipped",
};

const SPEC_CHECK_LABEL_EN: Record<string, string> = {
  "Głośność zintegrowana (LUFS)": "Integrated Loudness (LUFS)",
  "Szczyt rzeczywisty audio (dBTP)": "Audio True Peak (dBTP)",
  "Proporcje obrazu": "Aspect Ratio",
  "Klatkaż (FPS)": "Frame Rate (FPS)",
  "Rozdzielczość obrazu": "Video Resolution",
  "Format kontenera": "Container Format",
  "Kodek wideo": "Video Codec",
  "Format pikseli": "Pixel Format",
  "Kodek audio": "Audio Codec",
  "Liczba kanałów audio": "Audio Channels",
  "Obecność ścieżki audio": "Audio Track Presence",
  "Częstotliwość próbkowania audio (Hz)": "Audio Sample Rate (Hz)",
  "Czas trwania wideo (s)": "Video Duration (s)",
  "Czas trwania (s)": "Duration (s)",
  "Przepływność wideo (kbps)": "Video Bitrate (kbps)",
  "Przepływność audio (kbps)": "Audio Bitrate (kbps)",
  "Bitrate wideo": "Video Bitrate",
  "Bitrate audio": "Audio Bitrate",
  "Przestrzeń barw": "Color Space",
  "Typ skanowania": "Scan Type",
  "Skanowanie": "Scan Type",
  "Zakres głośności (LRA)": "Loudness Range (LRA)",
  "Szczyt próbki audio (dBFS)": "Audio Sample Peak (dBFS)",
  "Głębia bitowa audio": "Audio Bit Depth",
  "Profil kodeka wideo": "Video Codec Profile",
  "Poziom kodeka wideo": "Video Codec Level",
};

const SPEC_SOURCE_LABEL_EN: Record<string, string> = {
  "Specyfikacja profilu": "Profile Specification",
  "Zlecenie produkcyjne": "Production Order",
  Specyfikacja: "Specification",
};

const CHECK_DESC_EXACT_EN: Record<string, string> = {
  "Brak wartości w zleceniu produkcyjnym — wymagana ręczna weryfikacja.":
    "Missing value in production order — manual verification required.",
  "Brak zmierzonej wartości — wymagana ręczna weryfikacja.":
    "Missing measured value — manual verification required.",
  "Wartość parametru przekracza limit.": "Parameter value exceeds limit.",
  "Parametr spełnia wymóg specyfikacji profilu.":
    "Parameter meets profile specification requirement.",
};

export function translateSpecStatusLabel(
  statusLabel: string | undefined | null,
  verdict: HumanVerdictReport["verdict"] | undefined,
  lang: Language
): string {
  const raw = (statusLabel ?? "").trim();
  if (lang === "PL") {
    return raw || (verdict ?? "");
  }
  if (raw && SPEC_STATUS_EN_BY_LABEL[raw]) {
    return SPEC_STATUS_EN_BY_LABEL[raw];
  }
  if (verdict && SPEC_STATUS_EN_BY_VERDICT[verdict]) {
    return SPEC_STATUS_EN_BY_VERDICT[verdict];
  }
  return raw;
}

export function translateSpecCheckLabel(label: string, lang: Language): string {
  if (lang === "PL") return label;
  return SPEC_CHECK_LABEL_EN[label.trim()] ?? label;
}

export function translateSpecSourceLabel(
  sourceLabel: string,
  lang: Language
): string {
  if (lang === "PL") return sourceLabel;
  return SPEC_SOURCE_LABEL_EN[sourceLabel.trim()] ?? sourceLabel;
}

export function translateSpecCheckDescription(
  cleanedText: string,
  lang: Language
): string {
  if (lang === "PL" || !cleanedText) return cleanedText;

  const trimmed = cleanedText.trim();
  if (CHECK_DESC_EXACT_EN[trimmed]) {
    return CHECK_DESC_EXACT_EN[trimmed];
  }

  return trimmed
    .replace(/\bzmierzono:/gi, "measured:")
    .replace(/\bwymagano:/gi, "required:")
    .replace(/\bjedno z:/gi, "one of:")
    .replace(/(^|:\s*)tak(?=\s*(?:[;,)]|$))/gi, "$1yes")
    .replace(/(^|:\s*)nie(?=\s*(?:[;,)]|$))/gi, "$1no")
    .replace(/(^|:\s*)brak(?=\s*(?:[;,)]|$))/gi, "$1none")
    .replace(
      "Zalecany cel normalizacji platformy digital/social — zazwyczaj nie blokuje emisji (zweryfikuj ze specyfikacją w Cradle)",
      "Recommended digital/social platform normalization target — usually does not block delivery (verify with Cradle spec)"
    )
    .replace(
      "Przekroczony zalecany zapas True Peak (możliwe szczyty międzypróbkowe) — zazwyczaj nie blokuje emisji digital/YouTube; zalecany odsłuch",
      "Recommended True Peak headroom exceeded (possible inter-sample peaks) — usually does not block digital/YouTube delivery; listening check recommended"
    )
    .replace(
      "Przekroczony zalecany zapas True Peak, brak przesteru powyżej 0 dBFS",
      "Recommended True Peak headroom exceeded, no clipping above 0 dBFS"
    )
    .replace(
      "Silny przester cyfrowy powyżej +1.0 dBTP",
      "Severe digital clipping above +1.0 dBTP"
    )
    .replace(
      "Realny przester cyfrowy powyżej 0 dBFS",
      "Actual digital clipping above 0 dBFS"
    )
    .replace(
      "Długość 16–30 s dozwolona wyłącznie dla emisji CTV w orientacji poziomej 16:9 — potwierdź zakup mediowy",
      "Duration 16–30s is allowed only for CTV delivery in 16:9 landscape orientation — confirm media buy"
    )
    .replace(
      "taki sam poziom występował już w pliku Acceptance (kwestia mastera, nie eksportu Emission)",
      "same level was already present in the Acceptance file (master issue, not Emission export)"
    );
}

export function translateSpecSummary(
  summary: string | undefined | null,
  lang: Language
): string {
  const raw = (summary ?? "").trim();
  if (lang === "PL" || !raw) return raw;

  if (raw === "Plik spełnia wymagania specyfikacji.") {
    return "File meets specification requirements.";
  }

  if (raw === "Katalog profili specyfikacji jest niedostępny.") {
    return "Specification profile catalog is unavailable.";
  }

  const failMatch = raw.match(
    /^Plik nie spełnia wymagań specyfikacji:\s*wykryto\s+(\d+)\s+(?:błąd|błędy|błędów)(?:\s+oraz\s+(\d+)\s+(?:uwagę|uwagi|uwag)\s+do weryfikacji)?\.?$/i
  );
  if (failMatch) {
    const errCount = Number(failMatch[1]);
    const revCount = failMatch[2] ? Number(failMatch[2]) : 0;
    const errPart = `${errCount} ${errCount === 1 ? "error" : "errors"}`;
    const revPart =
      revCount > 0
        ? ` and ${revCount} ${revCount === 1 ? "item" : "items"} to review`
        : "";
    return `File does not meet specification requirements: ${errPart}${revPart} detected.`;
  }

  const reviewOnlyMatch = raw.match(
    /^(?:Plik wymaga ręcznej weryfikacji|Wymagana ręczna weryfikacja|Wykryto)\s*:?\s*(\d+)\s+(?:uwaga|uwagę|uwagi|uwag)(?:\s+do weryfikacji)?\.?$/i
  );
  if (reviewOnlyMatch) {
    const revCount = Number(reviewOnlyMatch[1]);
    return `${revCount} ${revCount === 1 ? "item requires" : "items require"} manual review.`;
  }

  const errSummaryMatch = raw.match(
    /^Nie udało się przeprowadzić walidacji specyfikacji technicznej\.(?:\s*\(Szczegóły:\s*(.+)\))?$/i
  );
  if (errSummaryMatch) {
    const details = errSummaryMatch[1]?.trim();
    return details
      ? `Failed to perform technical specification validation. (Details: ${details})`
      : "Failed to perform technical specification validation.";
  }

  return raw
    .replace(/^Plik spełnia wymagania specyfikacji/i, "File meets specification requirements")
    .replace(/^Plik nie spełnia wymagań specyfikacji/i, "File does not meet specification requirements")
    .replace(/wykryto/gi, "detected")
    .replace(/do weryfikacji/gi, "to review")
    .replace(/Szczegóły:/g, "Details:");
}

export function translateSpecSkipReason(
  skipReason: string | undefined | null,
  lang: Language
): string {
  const raw = (skipReason ?? "").trim();
  if (!raw) {
    return lang === "EN"
      ? "No technical specification profile was automatically matched for this emission file."
      : "Nie dopasowano automatycznie profilu specyfikacji technicznej dla tego pliku emisji.";
  }
  if (lang === "PL") return raw;

  const conflictMatch = raw.match(
    /^Konflikt proporcji(?:\s+dla wydawcy '([^']+)')?:\s*wymiary pliku \(([^)]+)\) nie zgadzają się z metadanymi Cradle \(([^)]+)\)\.?$/
  );
  if (conflictMatch) {
    const pubPart = conflictMatch[1] ? ` for publisher '${conflictMatch[1]}'` : "";
    return `Aspect ratio conflict${pubPart}: file dimensions (${conflictMatch[2]}) do not match Cradle metadata (${conflictMatch[3]}).`;
  }

  const replaceMetaTokens = (val: string) =>
    val
      .replace(/\bbrak wymiarów\b/g, "no dimensions")
      .replace(/\bnieznany format\b/g, "unknown format")
      .replace(/\bnieznany\b/g, "unknown");

  const ambiguousMatch = raw.match(
    /^Niejednoznaczne dopasowanie profilu dla wydawcy '([^']+)' \(wymiary:\s*([^,]+),\s*format:\s*([^)]+)\)\s*—\s*pominięto \(fail-closed\)\.?$/
  );
  if (ambiguousMatch) {
    return `Ambiguous profile match for publisher '${replaceMetaTokens(
      ambiguousMatch[1]
    )}' (dimensions: ${replaceMetaTokens(
      ambiguousMatch[2]
    )}, format: ${replaceMetaTokens(ambiguousMatch[3])}) — skipped (fail-closed).`;
  }

  const noMatchPub = raw.match(
    /^Brak pasującego profilu specyfikacji dla wydawcy '([^']+)' \(wymiary:\s*([^,]+),\s*format:\s*([^)]+)\)\.?$/
  );
  if (noMatchPub) {
    return `No matching specification profile for publisher '${replaceMetaTokens(
      noMatchPub[1]
    )}' (dimensions: ${replaceMetaTokens(
      noMatchPub[2]
    )}, format: ${replaceMetaTokens(noMatchPub[3])}).`;
  }

  const noMatchGeneric = raw.match(
    /^Nie dopasowano automatycznie profilu specyfikacji \(wydawca:\s*brak,\s*wymiary:\s*([^,]+),\s*format:\s*([^)]+)\)\.?$/
  );
  if (noMatchGeneric) {
    return `No specification profile automatically matched (publisher: none, dimensions: ${replaceMetaTokens(
      noMatchGeneric[1]
    )}, format: ${replaceMetaTokens(noMatchGeneric[2])}).`;
  }

  return raw;
}

export function translateSpecFlag(
  flag: HumanVerdictReport["flags"][number],
  lang: Language
): HumanVerdictReport["flags"][number] {
  if (lang === "PL") return flag;
  if (flag.code === "SPEC_HASH_UNVERIFIED") {
    return {
      ...flag,
      label: "Specification source unverified",
      description:
        "No source context was provided to verify the specification checksum or URL.",
    };
  }
  return flag;
}

export function translateQaVerdictReasoning(
  reasoning: string | undefined | null,
  lang: Language
): string {
  const raw = (reasoning ?? "").trim();
  if (lang === "PL" || !raw) return raw;

  let out = raw;

  // Top-level prefixes & suffixes
  out = out
    .replace(
      /^🚨 KRYTYCZNA RÓŻNICA \(REJECT\):/,
      "🚨 CRITICAL DIFFERENCE (REJECT):"
    )
    .replace(
      /^⚠️ WYMAGANA WERYFIKACJA \(REVIEW\):/,
      "⚠️ REVIEW REQUIRED:"
    )
    .replace(/Końcowy werdykt: REJECT\.$/, "Final verdict: REJECT.")
    .replace(/Końcowy werdykt: REVIEW\.$/, "Final verdict: REVIEW.")
    .replace(/Końcowy werdykt: APPROVE\.$/, "Final verdict: APPROVE.");

  // Exact / parameterized rules from DeterministicDecisionEngineV1 & comparison_service.py
  out = out
    .replace(
      "KRYTYCZNY BŁĄD WEJŚCIA: Metryki muszą być słownikiem. Wymuszono status REVIEW.",
      "CRITICAL INPUT ERROR: Metrics must be a dictionary. Forced REVIEW status."
    )
    .replace(
      /Niekompletny kontrakt metryk dla silnika deterministycznego \(brakujące\/niepoprawne flagi: ([^)]+)\)\. Wymagana weryfikacja człowieka \(REVIEW\)\./g,
      "Incomplete metrics contract for deterministic engine (missing/invalid flags: $1). Human review required (REVIEW)."
    )
    .replace(
      /Błąd silnika deterministycznego \(([^)]+)\)\. Wymagana weryfikacja człowieka \(REVIEW\)\./g,
      "Deterministic engine error ($1). Human review required (REVIEW)."
    )
    .replace(
      /Zgodność wideo \(([^)]+)\) jest poniżej bezwzględnego progu 95%\./g,
      "Video similarity ($1) is below the hard 95% threshold."
    )
    .replace(
      /Pliki różnią się długością o ([^\s]+)s i nie jest to zweryfikowana plansza ARPP\/Clearcast\./g,
      "Files differ in duration by $1s and this is not a verified ARPP/Clearcast slate."
    )
    .replace(
      /Krytyczna niezgodność ścieżki lektorskiej VO: zgodność tekstu wynosi ([^\s]+) \(poniżej progu 90%\)\./g,
      "Critical VO track mismatch: text similarity is $1 (below the 90% threshold)."
    )
    .replace(
      "Brak lub niepoprawna wartość metryki podobieństwa wideo (video_similarity).",
      "Missing or invalid video similarity metric (video_similarity)."
    )
    .replace(
      "Wykryto identyczność binarną plików wejściowych (DUPLICATE_INPUT) — wymagana weryfikacja poprawności pary.",
      "Binary duplicate input files detected (DUPLICATE_INPUT) — pair verification required."
    )
    .replace(
      "Asymetria ścieżek dźwiękowych: jeden plik posiada audio, a drugi jest całkowicie niemy (AUDIO_MISMATCH).",
      "Audio stream asymmetry: one file has audio while the other is completely silent (AUDIO_MISMATCH)."
    )
    .replace(
      "Niekompletna lub nieznana sonda obecności strumieni audio w plikach.",
      "Incomplete or unknown audio stream presence probe."
    )
    .replace(
      /Zgodność wideo \(([^)]+)\) znajduje się w strefie granicznej \(wymagany próg APPROVE >= 98\.0%\)\./g,
      "Video similarity ($1) is in the borderline zone (APPROVE requires >= 98.0%)."
    )
    .replace(
      /Rozbieżność czasu trwania ([^\s]+)s bez jednoznacznie zweryfikowanej planszy ARPP\/Clearcast\./g,
      "Duration discrepancy of $1s without a clearly verified ARPP/Clearcast slate."
    )
    .replace(
      "Asymetria ciszy: jeden z plików ma niemą ścieżkę audio (LUFS nieokreślony), drugi zawiera sygnał audio.",
      "Silence asymmetry: one file has a silent audio track (undefined LUFS), while the other contains an audio signal."
    )
    .replace(
      "Brakująca, pusta lub nienumeryczna różnica głośności LUFS przy porównywalnym audio.",
      "Missing, empty, or non-numeric LUFS loudness difference for comparable audio."
    )
    .replace(
      /Różnica głośności \|LUFS\|=([^\s]+) dB przekracza dopuszczalny próg tolerancji 3\.0 dB\./g,
      "Loudness difference |LUFS|=$1 dB exceeds the allowed 3.0 dB tolerance threshold."
    )
    .replace(
      "Brakująca lub nienumeryczna wartość podobieństwa spektralnego audio przy porównywalnym audio.",
      "Missing or non-numeric audio spectral similarity for comparable audio."
    )
    .replace(
      /Podobieństwo spektralne audio \(([^)]+)\) spadło poniżej progu 0\.98 dla identycznej pary\./g,
      "Audio spectral similarity ($1) dropped below the 0.98 threshold for an identical pair."
    )
    .replace(
      /Podobieństwo spektralne audio \(([^)]+)\) spadło poniżej minimalnego progu 0\.75\./g,
      "Audio spectral similarity ($1) dropped below the minimum 0.75 threshold."
    )
    .replace(
      "Brak wymaganego payloadu analizy mowy (speech_to_text).",
      "Missing required speech analysis payload (speech_to_text)."
    )
    .replace(
      "Błąd potoku Speech-to-Text: wykryto błąd wykonania modułu STT.",
      "Speech-to-Text pipeline error: STT module execution failed."
    )
    .replace(
      /Nieznany lub niekompletny status potoku Speech-to-Text \('([^']+)'\)\./g,
      "Unknown or incomplete Speech-to-Text pipeline status ('$1')."
    )
    .replace(
      "Wykryto flagę niepewności transkrypcji Whisper (is_uncertain=True) — ryzyko artefaktu / halucynacji.",
      "Whisper transcription uncertainty flag detected (is_uncertain=True) — artifact / hallucination risk."
    )
    .replace(
      "UNVERIFIED_NO_SPEECH_RESULT: Deklarowany brak mowy (completed legacy zero words) nie posiada pełnego potwierdzenia (brakujące/niepoprawne metryki Raw VAD, VAD, muzyki lub LUFS).",
      "UNVERIFIED_NO_SPEECH_RESULT: Declared no-speech result (completed legacy zero words) lacks full confirmation (missing/invalid Raw VAD, VAD, music, or LUFS metrics)."
    )
    .replace(
      "zbyt krótki transkrypt do wiarygodnej oceny zgodności lektora",
      "transcript too short for reliable voiceover match evaluation"
    )
    .replace(
      /Wykryto drobne różnice w treści lektorskiej: podobieństwo tekstu wynosi ([^\s]+) \(strefa REVIEW\)\./g,
      "Minor voiceover text differences detected: text similarity is $1 (REVIEW zone)."
    )
    .replace(
      "UNVERIFIED_NO_SPEECH_RESULT: Status completed_no_speech nie posiada pełnego potwierdzenia (brakujące/niepoprawne metryki Raw VAD, VAD, muzyki lub LUFS).",
      "UNVERIFIED_NO_SPEECH_RESULT: Status completed_no_speech lacks full confirmation (missing/invalid Raw VAD, VAD, music, or LUFS metrics)."
    )
    .replace(
      "UNVERIFIED_FULL_NO_SPEECH_SKIP: Pominięcie transkrypcji FULL_MODE_IDENTICAL_LOUDNESS_AND_NO_SPEECH nie spełnia pełnego zestawu zweryfikowanych warunków (wymagany komplet VAD, LUFS, brak muzyki i brak niepewności).",
      "UNVERIFIED_FULL_NO_SPEECH_SKIP: Transcription skip FULL_MODE_IDENTICAL_LOUDNESS_AND_NO_SPEECH does not meet the full verified criteria (requires complete VAD, LUFS, no music, and no uncertainty)."
    )
    .replace(
      "UNVERIFIED_FAST_PATH_AUDIO_SKIP: Pominięcie transkrypcji FAST_PATH_IDENTICAL_AUDIO nie spełnia warunków (wymagane audio_similarity >= 0.98, brak duplicate, brak mismatch, LUFS <= 3.0 i brak niepewności).",
      "UNVERIFIED_FAST_PATH_AUDIO_SKIP: Transcription skip FAST_PATH_IDENTICAL_AUDIO does not meet criteria (requires audio_similarity >= 0.98, no duplicate, no mismatch, LUFS <= 3.0, and no uncertainty)."
    )
    .replace(
      "UNVERIFIED_NO_AUDIO_STREAMS_SKIP: Pominięcie transkrypcji NO_AUDIO_STREAMS wymaga no_audio_tracks=True, acc_has_audio=False, emi_has_audio=False, audio_mismatch=False oraz braku niepewności i duplikatu.",
      "UNVERIFIED_NO_AUDIO_STREAMS_SKIP: Transcription skip NO_AUDIO_STREAMS requires no_audio_tracks=True, acc_has_audio=False, emi_has_audio=False, audio_mismatch=False, and no uncertainty or duplicate."
    )
    .replace(
      "UNTRUSTED_STT_SKIP_REASON: Pominięcie transkrypcji z niekanonicznym powodem spoza allowlisty.",
      "UNTRUSTED_STT_SKIP_REASON: Transcription skipped with a non-canonical reason outside the allowlist."
    )
    .replace(
      /Nowy klient \((\d+) historycznych decyzji, wymagane minimum (\d+)\) — zgodnie z włączoną polityką new_client_review_policy wymagana jest weryfikacja człowieka\./g,
      "New client ($1 historical decisions, minimum required $2) — human verification required per enabled new_client_review_policy."
    )
    // APPROVE parts
    .replace(
      /Obraz: zgodny \(similarity=([^,]+), (\d+) różnych klatek\)\./g,
      "Video: compliant (similarity=$1, $2 different frames)."
    )
    .replace(
      "Zweryfikowano format planszy ARPP/Clearcast.",
      "ARPP/Clearcast slate format verified."
    )
    .replace(
      /Długość plików zgodna \(różnica ([^\s]+)s\)\./g,
      "File durations match (difference $1s)."
    )
    .replace(
      "Audio: brak ścieżek dźwiękowych w obu plikach (DOOH/plik niemy — poprawny stan).",
      "Audio: no audio tracks in both files (DOOH/silent file — valid state)."
    )
    .replace(
      /Audio: zgodne spektralnie \(similarity=([^)]+)\)\./g,
      "Audio: spectrally compliant (similarity=$1)."
    )
    .replace(
      /Głośność: OK \(\|LUFS diff\|=([^\s]+) dB, norma <= 3\.0 dB\)\./g,
      "Loudness: OK (|LUFS diff|=$1 dB, limit <= 3.0 dB)."
    )
    .replace(
      "Pliki akceptu i emisji są identyczne (workflow Cradle: załącz ostatni plik).",
      "Acceptance and emission files are identical (Cradle workflow: attach latest file)."
    )
    .replace(
      /Transkrypcja pominięta na podstawie zweryfikowanej reguły optymalizacyjnej \(([^)]+)\)\./g,
      "Transcription skipped based on verified optimization rule ($1)."
    )
    .replace(
      "Transkrypcja: potwierdzony brak mowy / VO.",
      "Transcription: confirmed no speech / VO."
    )
    .replace(
      /Transkrypcja lektora w pełni zgodna \(text_similarity=([^)]+)\)\./g,
      "Voiceover transcription fully matched (text_similarity=$1)."
    );

  return out;
}
