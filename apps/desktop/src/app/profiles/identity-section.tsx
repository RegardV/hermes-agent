import { useEffect, useState } from 'react'

import { Button } from '@/components/ui/button'
import { GenerateButton } from '@/components/ui/generate-button'
import { Textarea } from '@/components/ui/textarea'
import { describeProfileAuto, updateProfileDescription } from '@/hermes'
import { AlertTriangle, Save } from '@/lib/icons'
import { notify, notifyError } from '@/store/notifications'
import type { ProfileInfo } from '@/types/hermes'

import { PanelPill, PanelSectionLabel } from '../overlays/panel'

// The role description is what the kanban decomposer routes work on
// (hermes_cli/kanban_decompose.py), so it's the highest-value field on a
// profile. Editable via PUT /api/profiles/{name}/description; the sparkle
// generates one through the auxiliary LLM (POST .../describe-auto), which
// mirrors `hermes profile describe <name> --auto`.
export function IdentitySection({ onSaved, profile }: { onSaved: () => void; profile: ProfileInfo }) {
  const saved = profile.description ?? ''
  const [text, setText] = useState(saved)
  const [saving, setSaving] = useState(false)
  const [generating, setGenerating] = useState(false)
  const [error, setError] = useState<null | string>(null)

  // Reset when switching profiles — otherwise the previous profile's draft
  // leaks into the next one's box.
  useEffect(() => {
    setText(saved)
    setError(null)
  }, [profile.name, saved])

  const dirty = text !== saved
  const busy = saving || generating

  async function handleSave() {
    setSaving(true)
    setError(null)

    try {
      await updateProfileDescription(profile.name, text)
      notify({ kind: 'success', title: 'Description saved', message: profile.name })
      onSaved()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save description')
    } finally {
      setSaving(false)
    }
  }

  async function handleGenerate() {
    setGenerating(true)
    setError(null)

    try {
      const result = await describeProfileAuto(profile.name)

      if (!result.ok) {
        setError(result.reason ?? 'Could not generate a description')

        return
      }

      setText(result.description ?? '')
      onSaved()
    } catch (err) {
      notifyError(err, 'Failed to generate description')
    } finally {
      setGenerating(false)
    }
  }

  return (
    <section className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <PanelSectionLabel className="text-[0.7rem] tracking-[0.14em]">Identity</PanelSectionLabel>
          {profile.description_auto && <PanelPill tone="warn">review</PanelPill>}
          {dirty && <span className="text-[0.65rem] text-muted-foreground">unsaved</span>}
        </div>
        <GenerateButton
          disabled={busy}
          generating={generating}
          generatingLabel="Generating…"
          label="Generate description"
          onGenerate={() => void handleGenerate()}
          size="icon"
          variant="ghost"
        />
      </div>

      <p className="text-xs text-muted-foreground">
        What this profile is good at. Used to route kanban work to the right profile.
      </p>

      <Textarea
        className="min-h-20 text-xs"
        disabled={busy}
        onChange={event => setText(event.target.value)}
        placeholder="e.g. Frontend specialist — React, design systems, accessibility."
        value={text}
      />

      {error && (
        <div className="flex items-start gap-2 rounded bg-destructive/10 px-3 py-2 text-xs text-destructive">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      <div className="flex justify-end">
        <Button disabled={!dirty || busy} onClick={() => void handleSave()} size="sm">
          <Save />
          {saving ? 'Saving…' : 'Save description'}
        </Button>
      </div>
    </section>
  )
}
