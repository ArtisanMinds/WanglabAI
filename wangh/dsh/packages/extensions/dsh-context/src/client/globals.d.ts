declare module '*.css' {}
declare module '*.svg?raw' { const value: string; export default value }
declare module 'simple-icons' {
  export interface SimpleIcon { path: string; title: string; hex: string }
  export const siGithub: SimpleIcon
  export const siGitlab: SimpleIcon
  export const siBitbucket: SimpleIcon
  export const siDeepseek: SimpleIcon
}
