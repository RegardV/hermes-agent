// How a profile reads to the user. `name` is the directory the profile lives
// in — it keys routing, config lookups, kanban assignees and the CLI alias, so
// it can never be swapped out. `display_name` is free text the user picked for
// the agent. Every user-facing label goes through here so an agent named
// "Jeeves" doesn't still read as "family" in half the app.

import type { ProfileInfo } from '@/types/hermes'

export function profileLabel(profile: ProfileInfo): string {
  return profile.display_name?.trim() || profile.name
}

// The tinted square glyphs show a single letter — derive it from the label so
// the initial matches the name actually on screen.
export function profileInitial(label: string): string {
  return (
    label
      .replace(/[^a-z0-9]/gi, '')
      .charAt(0)
      .toUpperCase() || '?'
  )
}
