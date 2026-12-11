export type IndicLanguageCode =
  | "en"
  | "hi"
  | "hi-Latn"
  | "mr"
  | "ta"
  | "te"
  | "bn"
  | "gu"
  | "kn";

export interface IndicLocaleOption {
  code: IndicLanguageCode;
  label: string;
  nativeLabel: string;
  sampleVoiceQuery: string;
}

export const INDIC_LOCALES: IndicLocaleOption[] = [
  {
    code: "en",
    label: "English",
    nativeLabel: "English (India)",
    sampleVoiceQuery: "I need running shoes under 2500 rupees size 9",
  },
  {
    code: "hi",
    label: "Hindi",
    nativeLabel: "हिन्दी",
    sampleVoiceQuery: "मुझे 2500 रुपये के अंदर रनिंग शूज चाहिए",
  },
  {
    code: "hi-Latn",
    label: "Hinglish",
    nativeLabel: "Hinglish",
    sampleVoiceQuery: "Mujhe 2500 ke under Nike ya Adidas running shoes chahiye",
  },
  {
    code: "mr",
    label: "Marathi",
    nativeLabel: "मराठी",
    sampleVoiceQuery: "मला 2500 रुपयांच्या आत रनिंग शूज हवे आहेत",
  },
  {
    code: "ta",
    label: "Tamil",
    nativeLabel: "தமிழ்",
    sampleVoiceQuery: "எனக்கு 2500 ரூபாய்க்குள் ரன்னிங் ஷூஸ் வேண்டும்",
  },
  {
    code: "te",
    label: "Telugu",
    nativeLabel: "తెలుగు",
    sampleVoiceQuery: "నాకు 2500 రూపాయల లోపు రన్నింగ్ షూస్ కావాలి",
  },
  {
    code: "bn",
    label: "Bengali",
    nativeLabel: "বাংলা",
    sampleVoiceQuery: "আমার 2500 টাকার মধ্যে রানিং জুতো দরকার",
  },
  {
    code: "gu",
    label: "Gujarati",
    nativeLabel: "ગુજરાતી",
    sampleVoiceQuery: "મને 2500 રૂપિયાની અંદર રનિંગ શૂઝ જોઈએ છે",
  },
  {
    code: "kn",
    label: "Kannada",
    nativeLabel: "ಕನ್ನಡ",
    sampleVoiceQuery: "ನನಗೆ 2500 ರೂಪಾಯಿ ಒಳಗೆ ರನ್ನಿಂಗ್ ಶೂಸ್ ಬೇಕು",
  },
];

export function getLocaleByCode(code: IndicLanguageCode): IndicLocaleOption {
  return INDIC_LOCALES.find((l) => l.code === code) ?? INDIC_LOCALES[0]!;
}
