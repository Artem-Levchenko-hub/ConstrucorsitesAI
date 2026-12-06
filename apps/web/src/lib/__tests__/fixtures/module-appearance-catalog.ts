import type { ModuleAppearanceCatalog } from "@/lib/api/max-module-projects";

export const testAppearanceCatalog: ModuleAppearanceCatalog = {
  palettes: [
    {
      id: "cobalt", name: "Кобальт и лёд",
      colors: {"primary": "#2447C8", "background": "#EEF2FF"},
      tokens: {"primary": "#2447C8", "on_primary": "#FFFFFF", "background": "#EEF2FF", "surface": "#FAFBFF", "text": "#161616", "muted": "#48494C", "border": "#CBCFDA", "banner": "#2447C8", "on_banner": "#FFFFFF", "selection": "#D2DAF7", "on_selection": "#161616"},
    },
    {
      id: "pine", name: "Хвоя и овёс",
      colors: {"primary": "#285247", "background": "#F5F0E4"},
      tokens: {"primary": "#285247", "on_primary": "#FFFFFF", "background": "#F5F0E4", "surface": "#FCFBF8", "text": "#161616", "muted": "#494845", "border": "#D1CDC3", "banner": "#285247", "on_banner": "#FFFFFF", "selection": "#D8DACE", "on_selection": "#161616"},
    },
    {
      id: "aubergine", name: "Баклажан и пудра",
      colors: {"primary": "#54294E", "background": "#F9EAF1"},
      tokens: {"primary": "#54294E", "on_primary": "#FFFFFF", "background": "#F9EAF1", "surface": "#FDF9FB", "text": "#161616", "muted": "#4A4748", "border": "#D5C8CE", "banner": "#54294E", "on_banner": "#FFFFFF", "selection": "#E2CFDA", "on_selection": "#161616"},
    },
    {
      id: "graphite", name: "Графит и лайм",
      colors: {"primary": "#252A20", "background": "#E5F8AD"},
      tokens: {"primary": "#252A20", "on_primary": "#FFFFFF", "background": "#E5F8AD", "surface": "#F8FDE9", "text": "#161616", "muted": "#464A39", "border": "#C4D495", "banner": "#252A20", "on_banner": "#FFFFFF", "selection": "#CADB99", "on_selection": "#161616"},
    },
    {
      id: "oxide", name: "Кирпич и лён",
      colors: {"primary": "#963A2F", "background": "#FFF2E5"},
      tokens: {"primary": "#963A2F", "on_primary": "#FFFFFF", "background": "#FFF2E5", "surface": "#FFFBF8", "text": "#161616", "muted": "#4C4946", "border": "#DACFC4", "banner": "#963A2F", "on_banner": "#FFFFFF", "selection": "#F0D8CC", "on_selection": "#161616"},
    },
    {
      id: "ocean", name: "Океан и туман",
      colors: {"primary": "#123F50", "background": "#E5F5F6"},
      tokens: {"primary": "#123F50", "on_primary": "#FFFFFF", "background": "#E5F5F6", "surface": "#F8FCFD", "text": "#161616", "muted": "#46494A", "border": "#C4D1D2", "banner": "#123F50", "on_banner": "#FFFFFF", "selection": "#C7DCDF", "on_selection": "#161616"},
    },
    {
      id: "mocha", name: "Мокко и миндаль",
      colors: {"primary": "#4A2D2A", "background": "#F3E5D6"},
      tokens: {"primary": "#4A2D2A", "on_primary": "#FFFFFF", "background": "#F3E5D6", "surface": "#FCF8F4", "text": "#161616", "muted": "#494642", "border": "#D0C4B7", "banner": "#4A2D2A", "on_banner": "#FFFFFF", "selection": "#DBCBBE", "on_selection": "#161616"},
    },
    {
      id: "espresso", name: "Эспрессо",
      colors: {"primary": "#523229", "background": "#FFF1E2", "highlight": "#F7AB7C"},
      tokens: {"primary": "#523229", "on_primary": "#FFFFFF", "background": "#FFF1E2", "surface": "#FFFBF7", "text": "#161616", "muted": "#4C4845", "border": "#DACEC1", "banner": "#F7AB7C", "on_banner": "#161616", "selection": "#FCD4B7", "on_selection": "#161616"},
    },
    {
      id: "northern-sea", name: "Северное море",
      colors: {"primary": "#164A5C", "background": "#E4F1F1", "highlight": "#F2A472"},
      tokens: {"primary": "#164A5C", "on_primary": "#FFFFFF", "background": "#E4F1F1", "surface": "#F8FBFB", "text": "#161616", "muted": "#454848", "border": "#C3CECE", "banner": "#F2A472", "on_banner": "#161616", "selection": "#EAD1BC", "on_selection": "#161616"},
    },
    {
      id: "aurora", name: "Северное сияние",
      colors: {"primary": "#BEE8C0", "background": "#20252E", "highlight": "#BEAFE9"},
      tokens: {"primary": "#BEE8C0", "on_primary": "#161616", "background": "#20252E", "surface": "#32363F", "text": "#FFFFFF", "muted": "#CCCDCF", "border": "#44484F", "banner": "#BEAFE9", "on_banner": "#161616", "selection": "#625F7D", "on_selection": "#FFFFFF"},
    },
  ],
  typography: [
    {
      id: "onest", heading: "Onest", body: "Onest",
      heading_stack: "\"Yleum Module Onest\", system-ui, sans-serif", body_stack: "\"Yleum Module Onest\", system-ui, sans-serif",
      heading_scale: 1.0,
    },
    {
      id: "golos", heading: "Golos Text", body: "Golos Text",
      heading_stack: "\"Yleum Module Golos Text\", system-ui, sans-serif", body_stack: "\"Yleum Module Golos Text\", system-ui, sans-serif",
      heading_scale: 1.0,
    },
    {
      id: "manrope", heading: "Manrope", body: "Manrope",
      heading_stack: "\"Yleum Module Manrope\", system-ui, sans-serif", body_stack: "\"Yleum Module Manrope\", system-ui, sans-serif",
      heading_scale: 1.0,
    },
    {
      id: "lora-onest", heading: "Lora", body: "Onest",
      heading_stack: "\"Yleum Module Lora\", Georgia, serif", body_stack: "\"Yleum Module Onest\", system-ui, sans-serif",
      heading_scale: 1.0,
    },
    {
      id: "unbounded-golos", heading: "Unbounded", body: "Golos Text",
      heading_stack: "\"Yleum Module Unbounded\", system-ui, sans-serif", body_stack: "\"Yleum Module Golos Text\", system-ui, sans-serif",
      heading_scale: 0.84,
    },
  ],
  font_stylesheet: "/api/max/module-projects/appearance/fonts/appearance.css",
};
