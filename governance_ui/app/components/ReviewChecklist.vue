<script setup lang="ts">
// The questions of the yearly review (DSFA annex 4.1), in one place for both ways to confirm. The personal
// data question follows the declaration: with personal data, a DSFA submitted to the DSB is part of it.
const review = defineModel<Review>({ required: true });
defineProps<{ personalData: boolean; error?: string }>();
</script>

<template>
    <UFormField label="Jährliche Prüfung" :error="error">
        <div class="space-y-2.5">
            <UCheckbox
                v-model="review.still_needed"
                variant="card"
                label="Der Wissensspeicher wird weiterhin benötigt."
            />
            <UCheckbox
                v-model="review.personal_data_reviewed"
                variant="card"
                :label="
                    personalData
                        ? 'Der Wissensspeicher enthält Personendaten. Die DSFA ist aktuell und wurde der Datenschutzbeauftragten im Rahmen einer Vorabkonsultation vorgelegt.'
                        : 'Der Wissensspeicher enthält weiterhin keine Personendaten.'
                "
            />
            <UCheckbox
                v-model="review.documents_reviewed"
                variant="card"
                label="Ich habe die Dokumente geprüft und nicht mehr benötigte Dokumente (insbesondere mit Personendaten) gelöscht."
            />
            <UCheckbox
                v-model="review.sharing_reviewed"
                variant="card"
                label="Die Freigaben sind noch aktuell."
            />
            <p class="text-sm text-muted pt-1">
                Trifft die Angabe zu den Personendaten nicht mehr zu, ändere die Angaben: Mit Personendaten ist eine
                Datenschutz-Folgenabschätzung (DSFA) nötig.
            </p>
        </div>
    </UFormField>
</template>
