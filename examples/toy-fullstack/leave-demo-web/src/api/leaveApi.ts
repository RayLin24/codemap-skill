import request from './http'

const API_BASE = '/api/v1/leaves'

export function submitLeave(data: { days: number }) {
  return request.post(`${API_BASE}`, data)
}

export function fetchLeaveDetail(leaveId: number) {
  return request.get(`${API_BASE}/${leaveId}`)
}

export function approveLeaveRequest(leaveId: number, approved: boolean) {
  return request.post(`${API_BASE}/${leaveId}/approve`, { approved })
}
