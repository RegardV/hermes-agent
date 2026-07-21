import { useCallback, useEffect, useRef, useState } from 'react'

import { PageLoader } from '@/components/page-loader'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { getKanbanBoards, type KanbanBoard, updateKanbanBoardLead } from '@/hermes'
import { useI18n } from '@/i18n'
import { AlertTriangle } from '@/lib/icons'
import { notify, notifyError } from '@/store/notifications'
import type { ProfileInfo } from '@/types/hermes'

import { PanelPill, PanelSectionLabel } from '../overlays/panel'

// Sentinel for "no per-board override" — Radix Select can't hold an empty
// string as a value, and the backend reads "" as "fall back to the global
// kanban.* config, then to the default profile".
const INHERIT = '__inherit__'

/** Per-team lead + fallback assignee. Only teams this profile belongs to are
 *  listed: a lead who isn't on the roster can't be routed work, so offering
 *  every board here would invite a config that silently strands tasks. */
export function TeamLeadSection({
  profile,
  profiles,
  refreshKey
}: {
  profile: ProfileInfo
  profiles: ProfileInfo[]
  refreshKey: number
}) {
  const { t } = useI18n()
  const p = t.profiles
  const [boards, setBoards] = useState<null | KanbanBoard[]>(null)
  const [error, setError] = useState<null | string>(null)
  const [saving, setSaving] = useState<null | string>(null)
  const requested = useRef(profile.name)

  const load = useCallback(async () => {
    try {
      const result = await getKanbanBoards()

      if (requested.current === profile.name) {
        setBoards(result.boards.filter(board => (board.roster ?? []).includes(profile.name)))
      }
    } catch (err) {
      if (requested.current === profile.name) {
        setError(err instanceof Error ? err.message : p.failedLoadTeams)
      }
    }
  }, [p, profile.name])

  useEffect(() => {
    requested.current = profile.name
    setBoards(null)
    setError(null)
    void load()
  }, [load, profile.name, refreshKey])

  async function handleChange(board: KanbanBoard, field: 'default_assignee' | 'orchestrator_profile', value: string) {
    const next = value === INHERIT ? '' : value

    setSaving(board.slug)

    try {
      await updateKanbanBoardLead(board.slug, { [field]: next })
      notify({ kind: 'success', title: p.teamUpdated, message: board.name || board.slug })
      await load()
    } catch (err) {
      notifyError(err, p.failedUpdateTeam)
    } finally {
      setSaving(null)
    }
  }

  return (
    <section className="space-y-2">
      <div className="flex items-center gap-2">
        <PanelSectionLabel className="text-[0.7rem] tracking-[0.14em]">{p.teamLeadTitle}</PanelSectionLabel>
        {boards && boards.length > 0 && <PanelPill tone="muted">{boards.length}</PanelPill>}
      </div>
      <p className="text-xs text-muted-foreground">{p.teamLeadDesc}</p>

      {error ? (
        <div className="flex items-start gap-2 rounded bg-destructive/10 px-3 py-2 text-xs text-destructive">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
          <span>{error}</span>
        </div>
      ) : !boards ? (
        <PageLoader className="min-h-16" label={p.teamsLoading} />
      ) : boards.length === 0 ? (
        <p className="text-xs text-muted-foreground/55">{p.teamLeadEmpty}</p>
      ) : (
        <ul className="space-y-3 rounded border border-foreground/10 p-2.5">
          {boards.map(board => (
            <li className="space-y-1.5" key={board.slug}>
              <p className="text-xs font-medium text-foreground">{board.name || board.slug}</p>
              {(
                [
                  ['orchestrator_profile', p.teamLeadRole],
                  ['default_assignee', p.teamFallbackRole]
                ] as const
              ).map(([field, label]) => (
                <div className="flex items-center gap-2" key={field}>
                  <span className="w-16 shrink-0 text-[0.66rem] text-muted-foreground">{label}</span>
                  <Select
                    disabled={saving === board.slug}
                    onValueChange={value => void handleChange(board, field, value)}
                    value={board[field] || INHERIT}
                  >
                    <SelectTrigger className="h-7 rounded text-xs">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value={INHERIT}>{p.teamInheritDefault}</SelectItem>
                      {profiles.map(candidate => (
                        <SelectItem key={candidate.name} value={candidate.name}>
                          {candidate.display_name?.trim() || candidate.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              ))}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
