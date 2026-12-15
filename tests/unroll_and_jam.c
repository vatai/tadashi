#include <stdio.h>

#define N 50

double sum[N], A[N][N], B[N][N], C[N][N];

void column_sums(int n) {
#pragma scop
  for (int i = 0; i < n; i++)
    for (int j = 0; j < n; j++)
      sum[j] += A[i][j];
#pragma endscop
}

void anti_diagonal(int n) {
#pragma scop
  for (int i = 1; i < n; i++)
    for (int j = 0; j < n - 1; j++)
      B[i][j] = B[i - 1][j + 1] + 1;
#pragma endscop
}

void square(int n) {
#pragma scop
  for (int i = 0; i < n; i++)
    for (int j = 0; j < n; j++)
      for (int k = 0; k < n; k++)
        C[i][j] += A[i][k] * A[k][j];
#pragma endscop
}

int main() {
  for (int i = 0; i < N; i++)
    for (int j = 0; j < N; j++)
      A[i][j] = 1.0 / (i + j + 1);
  column_sums(N);
  for (int j = 0; j < N; j++)
    B[0][j] = j;
  anti_diagonal(N);
  square(N);
  for (int j = 0; j < N; j++)
    printf("%f %f %f\n", sum[j], B[N - 1][j], C[j][N - 1 - j]);
  return 0;
}
