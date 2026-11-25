export const routes = [
  {
    path: '/hr',
    meta: { title: '人事管理' },
    children: [
      {
        path: 'leaves',
        name: 'LeavePage',
        meta: { title: '请假申请' },
        component: () => import('../views/leaves/LeavePage.vue'),
      },
    ],
  },
]
