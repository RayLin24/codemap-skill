<template>
  <div class="leave-page">Toy Leave Approval Page</div>
</template>

<script setup lang="ts">
import { submitLeave, fetchLeaveDetail, approveLeaveRequest } from '../../api/leaveApi'

async function handleSubmit(days: number) {
  const created = await submitLeave({ days })
  return fetchLeaveDetail(created.id)
}

async function handleApprove(leaveId: number) {
  return approveLeaveRequest(leaveId, true)
}
</script>
