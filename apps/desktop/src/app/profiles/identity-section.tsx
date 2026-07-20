import { useEffect, useState } from 'react'

import { Button } from '@/components/ui/button'
import { GenerateButton } from '@/components/ui/generate-button'
import { Textarea } from '@/components/ui/textarea'
import { describeProfileAuto, updateProfileDescription } from '@/hermes'
import { useI18n } from '@/i18n'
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
  const { t } = useI18n()
  const p = t.profiles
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
      notify({ kind: 'success', title: p.descriptionSaved, message: profile.name })
      onSaved()
    } catch (err) {
      setError(err instanceof Error ? err.message : p.failedSaveDescription)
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
        setError(result.reason ?? p.descriptionNotGenerated)

        return
      }

      setText(result.description ?? '')
      onSaved()
    } catch (err) {
      notifyError(err, p.failedGenerateDescription)
    } finally {
      setGenerating(false)
    }
  }

  return (
    <section className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <PanelSectionLabel className="text-[0.7rem] tracking-[0.14em]">{p.identityTitle}</PanelSectionLabel>
          {profile.description_auto && <PanelPill tone="warn">{p.identityReview}</PanelPill>}
          {dirty && <span className="text-[0.65rem] text-muted-foreground">{p.identityUnsaved}</span>}
        </div>
        <GenerateButton
          disabled={busy}
          generating={generating}
          generatingLabel={p.generatingDescription}
          label={p.generateDescription}
          onGenerate={() => void handleGenerate()}
          size="icon"
          variant="ghost"
        />
      </div>

      <p className="text-xs text-muted-foreground">{p.identityDesc}</p>

      <Textarea
        className="min-h-20 text-xs"
        disabled={busy}
        onChange={event => setText(event.target.value)}
        placeholder={p.identityPlaceholder}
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
          {saving ? p.saving : p.saveDescription}
        </Button>
      </div>
    </section>
  )
}
