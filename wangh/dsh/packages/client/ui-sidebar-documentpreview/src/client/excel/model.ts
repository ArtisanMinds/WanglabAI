/** Shared spreadsheet preview contract and parser limits. */
import type { Sheet } from '@fortune-sheet/core'

/** Resource limits applied before allocating FortuneSheet's dense cell matrices. */
export interface ExcelLimits {
  /** Maximum source file bytes. */
  maxBytes: number
  /** Maximum combined rectangular cell area across worksheets. */
  maxCells: number
  /** Maximum time allowed for one parser Worker. */
  timeoutMs: number
}

/** Content categories reported in stable order when XLSX preview omits them. */
export const EXCEL_UNSUPPORTED_FEATURES = ['charts', 'images', 'shapes', 'conditionalFormatting'] as const

/** A detected workbook feature that the spreadsheet preview does not display. */
export type ExcelUnsupportedFeature = typeof EXCEL_UNSUPPORTED_FEATURES[number]

/** Preview data, missing formula results, and detected content that is not displayed. */
export interface ExcelPreview {
  sheets: Sheet[]
  fullCalculationOnLoad?: boolean
  missingResults: number
  unsupportedFeatures: ExcelUnsupportedFeature[]
}
