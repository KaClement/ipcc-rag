import type { Report } from "./api";

export interface ReportInfo {
  id: Report;
  label: string;
  title: string;
  year: number;
  blurb: string;
}

export const REPORT_INFO: Record<Report, ReportInfo> = {
  SYR: {
    id: "SYR",
    label: "Synthesis Report",
    title: "Climate Change 2023",
    year: 2023,
    blurb: "Integrates the main findings of the three Working Group contributions and the special reports.",
  },
  WGI: {
    id: "WGI",
    label: "Working Group I",
    title: "The Physical Science Basis",
    year: 2021,
    blurb: "Observed and projected changes in the climate system: warming, extremes, sea level, carbon budgets.",
  },
  WGII: {
    id: "WGII",
    label: "Working Group II",
    title: "Impacts, Adaptation and Vulnerability",
    year: 2022,
    blurb: "Risks to ecosystems and societies, vulnerability, and the limits and options for adaptation.",
  },
  WGIII: {
    id: "WGIII",
    label: "Working Group III",
    title: "Mitigation of Climate Change",
    year: 2022,
    blurb: "Emission trends, mitigation pathways, and options across energy, land, industry and cities.",
  },
};
