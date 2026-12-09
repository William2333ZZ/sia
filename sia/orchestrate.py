def decide(request, history):
    return {'next': {'role': 'implementer', 'prompt': request}}


if __name__ == '__main__':
    print('我不会安排工作了')
