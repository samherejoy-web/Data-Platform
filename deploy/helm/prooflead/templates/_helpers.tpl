{{- define "labels" -}}
app.kubernetes.io/name: prooflead
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .part }}
{{- end }}

{{- define "image" -}}
{{ .root.Values.image.registry }}prooflead-{{ .name }}:{{ .root.Values.image.tag }}
{{- end }}

{{/* No pod has root rights or a right of the Linux kernel. */}}
{{- define "podSecurity" -}}
runAsNonRoot: true
# Kubernetes needs the number of the user in the image, and not its name.
runAsUser: {{ eq .image "web" | ternary 1000 10001 }}
seccompProfile: {type: RuntimeDefault}
{{- end }}

{{- define "containerSecurity" -}}
allowPrivilegeEscalation: false
capabilities: {drop: [ALL]}
{{- end }}

{{- define "spread" -}}
- maxSkew: 1
  topologyKey: kubernetes.io/hostname
  whenUnsatisfiable: ScheduleAnyway
  labelSelector:
    matchLabels: {{- include "labels" . | nindent 6 }}
{{- end }}

{{/* The values of the core service and of its workers. */}}
{{- define "coreEnv" -}}
- {name: PL_ENV, value: production}
- {name: PL_APP_URL, value: "https://{{ required "Set domain" .Values.domain }}"}
{{- range $key, $value := .Values.config }}
- {name: {{ $key }}, value: {{ $value | quote }}}
{{- end }}
{{- $needed := list "PL_DATABASE_URL" "PL_REDIS_URL" "PL_OPENSEARCH_URL" "PL_TOKEN_PUBLIC_KEY" "PL_DATA_KEYS" "PL_HASH_KEY" }}
{{- $optional := list "PL_S3_ACCESS_KEY" "PL_S3_SECRET_KEY" "PL_MODEL_KEY" "PL_REACHER_KEY" "PL_STRIPE_SECRET_KEY" "PL_STRIPE_WEBHOOK_SECRET" "PL_RAZORPAY_KEY_ID" "PL_RAZORPAY_KEY_SECRET" "PL_RAZORPAY_WEBHOOK_SECRET" }}
{{- range $needed }}
- name: {{ . }}
  valueFrom: {secretKeyRef: {name: {{ $.Values.secretName }}, key: {{ . }}}}
{{- end }}
{{- range $optional }}
- name: {{ . }}
  valueFrom: {secretKeyRef: {name: {{ $.Values.secretName }}, key: {{ . }}, optional: true}}
{{- end }}
{{- end }}
